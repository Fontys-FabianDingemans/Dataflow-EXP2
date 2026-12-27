"""Vraagt Claude om een adviserende review van een PR en schrijft het commentaar naar een bestand.

Lokaal proberen, zonder iets in een PR te zetten:
  python .github/llm-review/review.py --basis develop --kop HEAD --uit review.md

Claude krijgt de diff en mag alleen lezen in een kopie van de code. Geheimen gaan daar eerst uit.
"""
import argparse, fnmatch, html, json, os, pathlib, re, shutil, subprocess, sys, tarfile, tempfile

HIER = pathlib.Path(__file__).resolve().parent
MODEL, EFFORT = "claude-opus-5-5", "high"          # gelijk aan het onderzoek; anders gelden de cijfers niet
MAX_TEKENS = 200_000                               # grotere diffs overslaan, dat houdt de kosten voorspelbaar
PRINCIPES = ["SRP", "OCP", "LSP", "ISP", "DIP", "ARCH"]
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["bevindingen"], "properties": {
    "bevindingen": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["principe", "bestand", "regel", "uitleg", "zekerheid"],
        "properties": {"principe": {"enum": PRINCIPES}, "bestand": {"type": "string"}, "regel": {"type": "integer"},
                       "uitleg": {"type": "string"}, "zekerheid": {"enum": ["laag", "midden", "hoog"]}}}}}}

# Deze bestanden gaan nooit naar Claude.
GEHEIM = [".env*", "*.env", "*.sops.yaml", "*.sops.yml", "appsettings*.json", "launchsettings.json", "*secret*",
          "*.pfx", "*.pem", "*.key", "k8s/*", "clusters/*", "*compose*.y*ml"]
VERDACHT = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY|\bsk-[\w-]{20,}|\bgh[pousr]_\w{30,}|\bAKIA[0-9A-Z]{16}\b"
                      r"|(?i:password|passwd|api_?key|client_?secret)[\"']?\s*[=:]\s*[\"'][^\s\"'{}<>$]{8,}[\"']")
KOP = "### LLM-review: advies over SOLID en architectuur\n\n"
VOET = ("\n<sub>Dit is advies van een AI en houdt de PR niet tegen. In het onderzoek was ongeveer 1 op de 4 meldingen onterecht "
        "en werd niet elke fout gevonden. Beoordeel zelf of een melding klopt.</sub>\n")


def git(*args):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(f"git {args[0]} mislukt: {r.stderr.strip()}")
    return r.stdout


def is_geheim(pad):
    return any(fnmatch.fnmatchcase(doel.lower(), p) for p in GEHEIM for doel in (pad, pad.rsplit("/", 1)[-1]))


def controleer(tekst, waar):
    if VERDACHT.search(tekst):
        sys.exit(f"Gestopt: in {waar} staat iets dat op een geheim lijkt. Er is niets naar Claude gestuurd.")


def nummer(diff):
    """Zet voor elke regel van de diff het regelnummer in de nieuwe versie."""
    uit, n, in_hunk = [], 0, False
    for regel in diff.splitlines():
        if m := re.match(r"@@ -\S+ \+(\d+)", regel):
            n, in_hunk = int(m[1]), True
        elif regel.startswith("diff --git"):
            in_hunk = False
        elif in_hunk and regel[:1] in ("+", " ", ""):
            regel, n = f"{n:5} {regel}", n + 1
        elif in_hunk:
            regel = f"      {regel}"
        uit.append(regel)
    return "\n".join(uit) + "\n"


def maak_diff(basis, kop):
    """De diff van de PR, of None als er geen C#-code of projectbestand is gewijzigd."""
    begin = git("merge-base", basis, kop).strip()
    paden = [p for p in git("diff", "--no-renames", "--name-only", begin, kop).splitlines() if not is_geheim(p)]
    if not any(p.endswith((".cs", ".csproj")) for p in paden):
        return None
    diff = nummer(git("diff", "--no-renames", "--no-color", begin, kop, "--", *paden))
    controleer(diff, "de diff")
    return diff


def maak_kopie(kop, werk):
    """Kopie van de code zonder .git, geheimen, Claude-instellingen en symlinks (die kunnen naar buiten wijzen)."""
    tar, kopie = werk / "code.tar", werk / "code"
    git("archive", "-o", str(tar), kop)
    kopie.mkdir()
    with tarfile.open(tar) as t:
        for lid in t.getmembers():
            pad = lid.name
            if lid.isfile() and not is_geheim(pad) and not pad.startswith((".claude/", ".github/llm-review/")) and not pad.endswith("CLAUDE.md"):
                inhoud = t.extractfile(lid).read()
                controleer(inhoud.decode("utf-8", errors="replace"), pad)
                (kopie / pad).parent.mkdir(parents=True, exist_ok=True)
                (kopie / pad).write_bytes(inhoud)
    tar.unlink()
    return kopie


def claude(diff, map_):
    if not (pad := shutil.which("claude")):
        sys.exit("Claude Code is niet gevonden.")
    schoon = {k: v for k, v in os.environ.items() if v or k not in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")}
    r = subprocess.run([pad, "-p", "--model", MODEL, "--effort", EFFORT, "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
                        "--tools", "Read,Grep,Glob", "--permission-mode", "dontAsk", "--safe-mode", "--restricted",
                        "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands",
                        "--system-prompt", (HIER / "prompt.md").read_text(encoding="utf-8")],
                       input=f"De wijziging:\n\n{diff}", cwd=map_, env=schoon, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=10 * 60)
    try:
        antwoord = json.loads(r.stdout)
    except json.JSONDecodeError:
        sys.exit(f"Claude gaf geen geldig antwoord: {(r.stdout + r.stderr).strip()[-500:]}")
    if antwoord.get("is_error") or not isinstance(antwoord.get("structured_output"), dict):
        sys.exit(f"Claude gaf een fout: {str(antwoord.get('result'))[:500]}")
    return antwoord


def veilig(tekst):
    """De tekst komt van een AI die code van anderen leest: geen opmaak, links of @-meldingen doorlaten."""
    tekst = html.escape(" ".join(tekst.split()), quote=False).replace("@", "@\u200b").replace("://", ":\u200b//")
    return re.sub(r"([\\`*_\[\]|#!~])", r"\\\1", tekst)


def commentaar(antwoord):
    bevindingen = antwoord["structured_output"]["bevindingen"]
    if bevindingen:
        tekst = "| Principe | Plek | Uitleg | Zekerheid |\n|---|---|---|---|\n" + "".join(
            f"| {b['principe']} | {veilig(b['bestand'])}:{b['regel']} | {veilig(b['uitleg'])} | {b['zekerheid']} |\n" for b in bevindingen)
    else:
        tekst = "Geen problemen gevonden. Dat betekent niet dat er zeker niets mis is.\n"
    return KOP + tekst + VOET + (f"\n<sub>{MODEL}, {antwoord['duration_ms'] / 1000:.0f} s, "
                                 f"$ {antwoord.get('total_cost_usd', 0):.3f} (API-prijs)</sub>\n")


def main(argv=None, vraag=claude):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--basis", required=True)
    p.add_argument("--kop", required=True)
    p.add_argument("--uit", required=True, type=pathlib.Path)
    a = p.parse_args(argv)
    diff = maak_diff(a.basis, a.kop)
    if diff is None:
        tekst = KOP + "Geen C#-code gewijzigd, dus geen review gedaan.\n"
    elif len(diff) > MAX_TEKENS:
        tekst = KOP + f"De wijziging is te groot voor een review ({len(diff)} tekens, het maximum is {MAX_TEKENS}).\n"
    else:
        with tempfile.TemporaryDirectory(prefix="review-", ignore_cleanup_errors=True) as tmp:
            tekst = commentaar(vraag(diff, maak_kopie(a.kop, pathlib.Path(tmp).resolve())))
    a.uit.write_text(tekst, encoding="utf-8")


if __name__ == "__main__":
    main()
