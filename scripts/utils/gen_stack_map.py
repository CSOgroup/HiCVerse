#!/usr/bin/env python3
"""Generate docs/stack-map.html from the files that actually define the stack.

Everything on the page is read from source — docker-compose.yml, the Dockerfiles,
chromapi/requirements.txt, hgapi/requirements-slim.txt, frontend/package.json and its
lockfile. Nothing is typed by hand, so the page cannot quietly disagree with the repo the
way a hand-maintained table would. Re-run it after any dependency change:

    python3 scripts/utils/gen_stack_map.py

The point is not the inventory so much as the *pin status* column. Production images are
built on the VM rather than pulled from a registry, so an unpinned requirement is resolved
fresh at build time on a different machine — this page is what makes that visible per
component instead of buried in four different files.

Only the date is stamped, not the time, so regenerating on the same day is a no-op in git
unless something actually changed.

Requires PyYAML (already a transitive dependency of the dev tooling).
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import date
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - the message is the point
    raise SystemExit("PyYAML is required: pip install pyyaml")

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "stack-map.html"

# --- pin classification -----------------------------------------------------

EXACT, CAPPED, OPEN = "exact", "capped", "open"

PIN_LABEL = {
    EXACT: ("pinned", "Exact version. Rebuilds are reproducible."),
    CAPPED: ("capped", "Upper bound set, so a major-version break cannot land — but minor "
                       "and patch releases still vary between builds."),
    OPEN: ("unpinned", "No upper bound. Whatever is newest at build time is what ships."),
}


def classify(spec: str) -> str:
    """Classify a requirement specifier by how much it constrains the build."""
    if "==" in spec:
        return EXACT
    if "<" in spec:
        return CAPPED
    return OPEN


def classify_image(ref: str) -> str:
    """Docker image tags: a bare name or :latest floats, anything else is at least capped."""
    if "@sha256:" in ref:
        return EXACT
    tag = ref.rsplit(":", 1)[-1] if ":" in ref.rsplit("/", 1)[-1] else ""
    if not tag or tag == "latest":
        return OPEN
    # A full x.y.z tag is as exact as tags get; a major-only tag still floats within it.
    return EXACT if re.fullmatch(r"v?\d+\.\d+\.\d+.*", tag) else CAPPED


# --- readers ----------------------------------------------------------------

def read_requirements(path: Path) -> list[tuple[str, str, str]]:
    """(name, specifier, pin-class) for each declared requirement."""
    rows = []
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+(?:\[[^\]]+\])?)\s*(.*)$", line)
        if not m:
            continue
        name, spec = m.group(1), m.group(2).strip()
        rows.append((name, spec or "—", classify(spec) if spec else OPEN))
    return rows


def read_dockerfile_bases(path: Path) -> list[str]:
    return re.findall(r"^FROM\s+(\S+)", path.read_text(), flags=re.M)


def read_services(compose: Path) -> list[dict]:
    doc = yaml.safe_load(compose.read_text())
    out = []
    for name, svc in (doc.get("services") or {}).items():
        image = svc.get("image")
        build = (svc.get("build") or {}).get("context") if isinstance(svc.get("build"), dict) \
            else svc.get("build")
        out.append({
            "name": name,
            "image": image,
            "build": build,
            "profiles": svc.get("profiles") or [],
            "pin": classify_image(image) if image else None,
        })
    return out


def read_frontend(pkg: Path, lock: Path) -> tuple[list[tuple[str, str, str]], int, bool]:
    """Declared ranges alongside the version the lockfile actually resolves to."""
    declared = json.loads(pkg.read_text())
    deps = {**declared.get("dependencies", {}), **declared.get("devDependencies", {})}
    locked = json.loads(lock.read_text()).get("packages", {})

    interesting = ["@angular/core", "@angular/cli", "typescript", "rxjs", "d3", "higlass"]
    rows = []
    for name in interesting:
        if name not in deps:
            continue
        resolved = locked.get(f"node_modules/{name}", {}).get("version", "—")
        rows.append((name, deps[name], resolved))

    # Every declared dependency present in the lock is the thing that makes `npm ci` viable.
    in_sync = all(f"node_modules/{n}" in locked for n in deps)
    return rows, len(locked), in_sync


def git_short_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return "unknown"


# --- rendering --------------------------------------------------------------

CSS = """
:root{--bg:#0b0c10;--panel:#15161d;--line:rgba(255,255,255,.09);--fg:#e8eaf2;
--muted:#98a0b3;--violet:#a78bfa;--orange:#ff8f6b;--ok:#34d399;--warn:#fbbf24;--bad:#f87171}
*{box-sizing:border-box}
body{margin:0;padding:2.2rem 1.4rem 4rem;background:var(--bg);color:var(--fg);
font:15px/1.55 Inter,system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto}
h1{font-size:1.9rem;font-weight:900;letter-spacing:-.02em;margin:0 0 .25rem}
h2{font-size:.78rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;
color:var(--violet);margin:2.6rem 0 .7rem}
.sub{color:var(--muted);margin:0 0 .3rem}
.lede{color:var(--muted);max-width:70ch;margin:1.2rem 0 0}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);
border-radius:12px;overflow:hidden;margin:.4rem 0 0}
th,td{text-align:left;padding:.55rem .8rem;border-bottom:1px solid var(--line);
font-size:.88rem;vertical-align:top}
th{font-size:.7rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);
background:rgba(255,255,255,.03);font-weight:800}
tr:last-child td{border-bottom:0}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.86em}
.tag{display:inline-block;padding:.08rem .5rem;border-radius:999px;font-size:.7rem;
font-weight:800;white-space:nowrap}
.exact{background:rgba(52,211,153,.14);color:var(--ok);border:1px solid rgba(52,211,153,.3)}
.capped{background:rgba(251,191,36,.13);color:var(--warn);border:1px solid rgba(251,191,36,.3)}
.open{background:rgba(248,113,113,.13);color:var(--bad);border:1px solid rgba(248,113,113,.32)}
.note{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--violet);
border-radius:0 10px 10px 0;padding:.8rem 1rem;margin:.9rem 0;color:var(--muted);
max-width:78ch;font-size:.9rem}
.note b{color:var(--fg)}
footer{margin-top:3rem;color:var(--muted);font-size:.8rem;border-top:1px solid var(--line);
padding-top:.9rem}
@media(max-width:640px){table{display:block;overflow-x:auto}}
"""


def tag(pin: str) -> str:
    label, _ = PIN_LABEL[pin]
    return f'<span class="tag {pin}">{label}</span>'


def build_html() -> str:
    services = read_services(ROOT / "docker-compose.yml")
    chromapi = read_requirements(ROOT / "chromapi" / "requirements.txt")
    hgapi = read_requirements(ROOT / "hgapi" / "requirements-slim.txt")
    fe_rows, fe_locked, fe_sync = read_frontend(
        ROOT / "frontend" / "package.json", ROOT / "frontend" / "package-lock.json")

    bases = {}
    for svc, df in (("frontend", "frontend/Dockerfile"),
                    ("chromapi / celery-worker", "chromapi/Dockerfile"),
                    ("higlass-api", "hgapi/Dockerfile")):
        p = ROOT / df
        if p.exists():
            bases[svc] = read_dockerfile_bases(p)

    def counts(rows):
        c = {EXACT: 0, CAPPED: 0, OPEN: 0}
        for r in rows:
            c[r[2]] += 1
        return c

    ca, hg = counts(chromapi), counts(hgapi)

    h = [f"<style>{CSS}</style>", "<main>"]
    h.append("<h1>HiCVerse — stack map</h1>")
    h.append(f'<p class="sub">Generated from source at commit <code>{git_short_sha()}</code> '
             f'on {date.today().isoformat()}.</p>')
    h.append(
        '<p class="lede">Every row is read from the repository, not maintained by hand. '
        'The column that matters is <b>pin status</b>: production images are built on the '
        'VM rather than pulled from a registry, so an unpinned requirement is resolved '
        'fresh at build time on a different machine — and would land in production without '
        'appearing in any diff.</p>')

    # Services
    h.append("<h2>Services</h2><table><tr><th>Service</th><th>Image or build context</th>"
             "<th>Profile</th><th>Pin</th></tr>")
    for s in services:
        src = f'<code>{s["image"]}</code>' if s["image"] else f'built from <code>{s["build"]}</code>'
        prof = ", ".join(s["profiles"]) or "default"
        h.append(f'<tr><td><b>{s["name"]}</b></td><td>{src}</td><td>{prof}</td>'
                 f'<td>{tag(s["pin"]) if s["pin"] else "—"}</td></tr>')
    h.append("</table>")

    # Base images
    h.append("<h2>Base images</h2><table><tr><th>Built service</th><th>FROM</th></tr>")
    for svc, imgs in bases.items():
        h.append(f'<tr><td><b>{svc}</b></td><td>' +
                 " → ".join(f"<code>{i}</code>" for i in imgs) + "</td></tr>")
    h.append("</table>")

    # chromapi
    h.append(f"<h2>chromapi — Python ({ca[EXACT]} pinned, {ca[CAPPED]} capped, "
             f"{ca[OPEN]} unpinned)</h2>")
    h.append("<table><tr><th>Package</th><th>Specifier</th><th>Pin</th></tr>")
    for name, spec, pin in chromapi:
        h.append(f'<tr><td><code>{name}</code></td><td><code>{spec}</code></td>'
                 f'<td>{tag(pin)}</td></tr>')
    h.append("</table>")

    # hgapi
    h.append(f"<h2>higlass-api — Python ({hg[EXACT]} pinned, {hg[CAPPED]} capped, "
             f"{hg[OPEN]} unpinned)</h2>")
    if hg[OPEN]:
        h.append(f'<div class="note"><b>{hg[OPEN]} of {len(hgapi)} dependencies have no '
                 'upper bound.</b> This image is built on the VM like the others, so those '
                 'resolve to whatever is newest at build time.</div>')
    h.append("<table><tr><th>Package</th><th>Specifier</th><th>Pin</th></tr>")
    for name, spec, pin in hgapi:
        h.append(f'<tr><td><code>{name}</code></td><td><code>{spec}</code></td>'
                 f'<td>{tag(pin)}</td></tr>')
    h.append("</table>")

    # frontend
    h.append("<h2>frontend — Node</h2>")
    sync_msg = ('<div class="note"><b>Lockfile is in sync with package.json</b>, which is '
                'what makes <code>npm ci</code> viable — it installs the lock exactly and '
                f'fails if the two disagree. {fe_locked} packages locked.</div>'
                if fe_sync else
                '<div class="note"><b>Lockfile is NOT in sync with package.json.</b> '
                '<code>npm ci</code> will fail. Regenerate with '
                '<code>npm install --package-lock-only</code>.</div>')
    h.append(sync_msg)
    h.append("<table><tr><th>Package</th><th>Declared</th><th>Locked</th></tr>")
    for name, declared, resolved in fe_rows:
        h.append(f'<tr><td><code>{name}</code></td><td><code>{declared}</code></td>'
                 f'<td><code>{resolved}</code></td></tr>')
    h.append("</table>")

    h.append('<footer>Regenerate with <code>python3 scripts/utils/gen_stack_map.py</code>. '
             'Do not edit this file by hand — it is overwritten.</footer>')
    h.append("</main>")
    return "\n".join(h)


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build_html() + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
