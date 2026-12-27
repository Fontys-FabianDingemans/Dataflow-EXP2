"""Tests zonder Claude. Draaien: python -m unittest discover -s .github/llm-review"""
import os, pathlib, subprocess, sys, tempfile, unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import review


def antwoord(*bevindingen):
    return dict(structured_output=dict(bevindingen=list(bevindingen)), duration_ms=6700, total_cost_usd=0.029)


class Review(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.oud = os.getcwd()
        os.chdir(self.tmp.name)
        self.g("init", "-q", "-b", "develop")
        self.schrijf({"A.cs": "een\ntwee\n", "CLAUDE.md": "x", ".claude/settings.json": "{}", "appsettings.json": "{}", "k8s/a.yaml": "x"})
        self.basis = self.commit()

    def tearDown(self):
        os.chdir(self.oud)
        self.tmp.cleanup()

    def g(self, *a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *a],
                              check=True, capture_output=True, text=True).stdout.strip()

    def schrijf(self, bestanden):
        for pad, tekst in bestanden.items():
            pathlib.Path(pad).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(pad).write_text(tekst, encoding="utf-8")

    def commit(self):
        self.g("add", "-A")
        self.g("commit", "-q", "-m", "x")
        return self.g("rev-parse", "HEAD")

    def draai(self, vraag):
        review.main(["--basis", self.basis, "--kop", "HEAD", "--uit", "uit.md"], vraag)
        return pathlib.Path("uit.md").read_text(encoding="utf-8")

    def niet(self, *_):
        self.fail("Claude mag hier niet worden aangeroepen")

    def test_wat_claude_krijgt(self):
        self.schrijf({"A.cs": "een\ntwee\ndrie\n", "appsettings.json": '{"geheim": 1}'})
        # Een symlink in git, zonder dat Windows er een hoeft te kunnen maken.
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], input="/proc/self/environ", check=True, capture_output=True, text=True).stdout.strip()
        self.g("add", "-A")
        self.g("update-index", "--add", "--cacheinfo", f"120000,{blob},link.cs")
        self.g("commit", "-q", "-m", "x")
        gezien = {}

        def nep(diff, map_):
            gezien.update(diff=diff, bestanden=sorted(p.relative_to(map_).as_posix() for p in map_.rglob("*") if p.is_file() or p.is_symlink()))
            return antwoord()
        self.assertIn("Geen problemen gevonden", self.draai(nep))
        self.assertIn("    3 +drie", gezien["diff"])
        self.assertNotIn("geheim", gezien["diff"])
        self.assertEqual(gezien["bestanden"], ["A.cs"])

    def test_geheim_stopt(self):
        self.schrijf({"A.cs": 'var password = "' + "abcdefgh12" + '";\n'})
        self.commit()
        with self.assertRaises(SystemExit):
            self.draai(self.niet)

    def test_geen_code_en_te_groot(self):
        self.schrijf({"README.md": "x"})
        self.commit()
        self.assertIn("geen review gedaan", self.draai(self.niet))
        self.schrijf({"A.cs": "x" * (review.MAX_TEKENS + 1)})
        self.commit()
        self.assertIn("te groot", self.draai(self.niet))

    def test_commentaar_is_onschadelijk(self):
        tekst = review.commentaar(antwoord(dict(principe="DIP", bestand="A.cs", regel=3, zekerheid="hoog",
                                                uitleg="Hoi @team | <img src=x>\n[klik](https://kwaad.nl)")))
        rij = [r for r in tekst.splitlines() if r.startswith("| DIP")][0]
        for fout in ("@team", "<img", "[klik]", "https://", " | <"):
            self.assertNotIn(fout, rij)
        self.assertIn("A.cs:3", rij)
        self.assertIn("houdt de PR niet tegen", tekst)


if __name__ == "__main__":
    unittest.main()
