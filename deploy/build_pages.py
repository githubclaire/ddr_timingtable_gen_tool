#!/usr/bin/env python3
"""Build the static GitHub Pages site (pure-browser DDR Timing Tool).

The generated site contains:
  * index.html          templates/gui.html with the static-mode bridge injected
  * browser-bridge.js   web/browser_bridge.js
  * py/                 Python modules + gen_timing_params + manifest.json
  * vendor/pyodide/     pinned Pyodide 0.26.4 runtime assets

Nothing is uploaded to a server: the browser executes the same Python parsing,
generation and firmware-replacement code via Pyodide.  Files are fetched at
runtime from the same GitHub Pages origin so no third-party CDN is needed.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import docs_render  # noqa: E402
DEFAULT_OUT = ROOT / '_site'
PYODIDE_VERSION = '0.26.4'
PYODIDE_CDN = 'https://cdn.jsdelivr.net/pyodide/v%s/full/' % PYODIDE_VERSION
PYODIDE_FILES = (
    ('pyodide.js', 'c0069107621d5b942a659e737a12e774cc0451feaa2256f475d72e071d844ec7'),
    ('pyodide.asm.js', '919560652ed3dad3707cb3a394785da1e046fb13dc0defa162058ff230cb7eed'),
    ('pyodide.asm.wasm', 'b7e66a19427a55010ac3367c1b6c64b893f9826f783412945fdf0c3337f3bc94'),
    ('pyodide-lock.json', 'cd50b49de944c579045e122fe8628b31f9ce446379f032f36c05e273d38766e0'),
    ('python_stdlib.zip', '72894522b791858b9d613ac786b951d8b5094035dcf376313ea24a466810f336'),
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def download_file(url, dest, expected_sha256=None, retries=3):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.tmp')
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'ddr-timing-pages-builder/1'})
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, 'wb') as out:
                shutil.copyfileobj(resp, out)
            os.replace(str(tmp), str(dest))
            if expected_sha256:
                actual = sha256_file(dest)
                if actual != expected_sha256:
                    raise ValueError('checksum mismatch for %s: got %s expected %s' %
                                     (dest.name, actual, expected_sha256))
            return
        except Exception as exc:  # pragma: no cover - network path
            last_err = exc
            try:
                os.remove(str(tmp))
            except OSError:
                pass
    raise RuntimeError('failed to download %s after %d attempts: %s' %
                       (url, retries, last_err))


def copy_pyodide(out_dir, pyodide_dir=None, download=True):
    vendor_dir = Path(out_dir) / 'vendor' / 'pyodide'
    vendor_dir.mkdir(parents=True, exist_ok=True)
    if pyodide_dir:
        pyodide_dir = Path(pyodide_dir)
    for name, checksum in PYODIDE_FILES:
        src = pyodide_dir / name if pyodide_dir else None
        dest = vendor_dir / name
        if src is not None and src.is_file():
            shutil.copy2(src, dest)
        elif download:
            download_file(PYODIDE_CDN + name, dest, expected_sha256=checksum)
        else:
            raise FileNotFoundError('missing Pyodide asset %s in %s' %
                                    (name, pyodide_dir))


def copy_python_sources(out_dir):
    py_dir = Path(out_dir) / 'py'
    py_dir.mkdir(parents=True, exist_ok=True)
    names = []
    # All root-level Python modules keep imports self-contained, plus the
    # extensionless gen_timing_params script invoked by the GUI.
    for entry in sorted(ROOT.iterdir()):
        if not entry.is_file():
            continue
        if entry.suffix == '.py' or entry.name == 'gen_timing_params':
            shutil.copy2(entry, py_dir / entry.name)
            names.append(entry.name)
    template_json = ROOT / 'orbit_config_template.json'
    if template_json.is_file():
        shutil.copy2(template_json, py_dir / template_json.name)
        names.append(template_json.name)
    manifest = {'files': sorted(names), 'pyodide_version': PYODIDE_VERSION}
    (py_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return names


def build_site(out_dir, pyodide_dir=None, download=True):
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    (out_dir / '.nojekyll').write_text('')

    template = (ROOT / 'templates' / 'gui.html').read_text(encoding='utf-8')
    inject = (
        '\n<!-- static GitHub Pages build: browser-side Pyodide backend -->\n'
        '<script>window.DDR_STATIC_MODE = true;</script>\n'
        '<script src="./browser-bridge.js"></script>\n'
    )
    marker = '</body>'
    if marker not in template:
        raise RuntimeError('templates/gui.html has no </body>')
    template = template.replace(marker, inject + marker, 1)
    (out_dir / 'index.html').write_text(template, encoding='utf-8')

    bridge_src = ROOT / 'web' / 'browser_bridge.js'
    if not bridge_src.is_file():
        raise FileNotFoundError('missing %s' % bridge_src)
    shutil.copy2(bridge_src, out_dir / 'browser-bridge.js')

    # Customer-facing guides: rendered standalone HTML pages linked from the
    # GUI, plus the raw Markdown sources for downloading/diffing.
    guide_dir = out_dir / 'docs'
    docs_dir = ROOT / 'docs'
    guide_dir.mkdir(parents=True, exist_ok=True)
    for doc_name in docs_render.guide_names():
        guide_md = docs_dir / (doc_name + '.md')
        if not guide_md.is_file():
            continue
        shutil.copy2(guide_md, guide_dir / guide_md.name)
        html_doc = docs_render.render_guide_file(doc_name, docs_dir)
        (guide_dir / (doc_name + '.html')).write_text(html_doc, encoding='utf-8')

    py_names = copy_python_sources(out_dir)
    copy_pyodide(out_dir, pyodide_dir=pyodide_dir, download=download)
    size = sum(p.stat().st_size for p in out_dir.rglob('*') if p.is_file())
    print('Built static site at %s (%d Python files, %.1f MiB)' %
          (out_dir, len(py_names), size / (1024.0 * 1024.0)))
    return out_dir


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output', default=str(DEFAULT_OUT))
    ap.add_argument('--pyodide-dir', default=os.environ.get('PYODIDE_DIR'),
                    help='optional local directory with Pyodide 0.26.4 assets')
    ap.add_argument('--no-download', action='store_true',
                    help='fail instead of downloading missing Pyodide assets')
    args = ap.parse_args()
    build_site(args.output, pyodide_dir=args.pyodide_dir,
               download=not args.no_download)
    return 0


if __name__ == '__main__':
    sys.exit(main())
