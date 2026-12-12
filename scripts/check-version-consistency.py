"""Check that every version ANAE declares agrees with its source of truth.

ANAE keeps several independent version lines (see ``docs/versioning.md``):

* the ANAE Studio product and the ``anae-sdk`` distribution share ``VERSION``;
* the SoundGraph execution schema is its own contract version;
* the subgraph-definition ``schemaVersion``, the v4 project format and the v1
  HTTP API move only when their own shape changes.

A manual edit to one of them is easy to forget in another place, so this script
reads every declaration from the file that owns it and compares them. It exits
non-zero with one line per disagreement.

Usage (from the repository root)::

    python -B scripts/check-version-consistency.py
    python -B scripts/check-version-consistency.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
PYTHON_DIR = ROOT / "packages" / "anae-core" / "python"
DOCS_DIR = ROOT / "apps" / "anae-editor" / "src" / "docs"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _search(pattern: str, text: str, *, label: str) -> str:
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        raise ValueError(f"cannot find {label} (pattern {pattern!r})")
    return match.group(1)


def declared_versions() -> Dict[str, Any]:
    """Read every version declaration from the file that owns it."""

    facts: Dict[str, Any] = {}
    facts["release"] = _read(ROOT / "VERSION").strip()
    facts["packageJson"] = json.loads(_read(ROOT / "package.json"))["version"]
    facts["packageLock"] = json.loads(_read(ROOT / "package-lock.json"))["name"]
    facts["pyproject"] = _search(
        r'^version\s*=\s*"([^"]+)"',
        _read(PYTHON_DIR / "pyproject.toml"), label="pyproject version")
    facts["anae"] = _search(
        r'^__version__\s*=\s*"([^"]+)"',
        _read(PYTHON_DIR / "anae" / "__init__.py"), label="anae.__version__")
    facts["anaeSdk"] = _search(
        r'^__version__\s*=\s*"([^"]+)"',
        _read(PYTHON_DIR / "anae_sdk" / "__init__.py"), label="anae_sdk.__version__")
    facts["anaeCore"] = _search(
        r'^__version__\s*=\s*"([^"]+)"',
        _read(PYTHON_DIR / "anae_core" / "__init__.py"), label="anae_core.__version__")

    schema_path = _search(
        r'DEFAULT_SCHEMA_PATH\s*=\s*[^\n]*?"(anae-[0-9.]+\.schema\.json)"',
        _read(PYTHON_DIR / "anae_core" / "schema.py"), label="default schema path")
    facts["schemaFile"] = schema_path
    facts["schema"] = _search(r"anae-([0-9.]+)\.schema\.json", schema_path,
                              label="schema version")
    schema_document = json.loads(_read(ROOT / "docs" / "contracts" / schema_path))
    facts["schemaTitle"] = schema_document.get("title", "")
    facts["schemaConst"] = (
        (schema_document.get("$defs") or {}).get("SchemaVersion") or {}).get("const", "")

    authoring = _read(PYTHON_DIR / "anae_core" / "authoring.py")
    facts["subgraphDefinition"] = _search(
        r'"([0-9.]+)"\s+if\s+len\(sample_nodes\)', authoring,
        label="subgraph schemaVersion with sample slots")
    facts["subgraphDefinitionPlain"] = _search(
        r'else\s+"([0-9.]+)"', authoring,
        label="subgraph schemaVersion without sample slots")
    if facts["subgraphDefinition"] != "0.3.0":
        raise ValueError("the subgraph schemaVersion default is not 0.3.0")
    facts["projectFormat"] = _search(
        r'kind\s*=\s*"(v[0-9]+)"',
        _read(PYTHON_DIR / "anae_core" / "project_v4.py"), label="project format kind")
    api_versions = set(re.findall(
        r'"/api/anae/(v[0-9]+)/', _read(ROOT / "services" / "anae-api" / "app.py")))
    if len(api_versions) != 1:
        raise ValueError(f"the HTTP service mixes API versions: {sorted(api_versions)}")
    facts["httpApi"] = api_versions.pop()
    client_versions = set(re.findall(
        r"/api/anae/(v[0-9]+)",
        _read(ROOT / "packages" / "anae-api-client" / "src" / "index.ts")))
    facts["httpApiClient"] = sorted(client_versions)

    catalog = json.loads(_read(PYTHON_DIR / "anae_sdk" / "module-catalog.json"))
    facts["moduleDefinitions"] = len(catalog)
    facts["moduleIds"] = len({entry["id"] for entry in catalog})

    frontend = _read(DOCS_DIR / "sdkVersion.ts")
    facts["frontendReleaseFallback"] = _search(
        r'export const RELEASE_VERSION: string =[\s\S]*?: "([^"]+)";',
        frontend, label="frontend release fallback")
    facts["frontendSchema"] = _search(
        r'export const SOUNDGRAPH_SCHEMA_VERSION = "([^"]+)";',
        frontend, label="frontend schema version")
    facts["frontendSubgraphDefinition"] = _search(
        r'export const SUBGRAPH_DEFINITION_VERSION = "([^"]+)";',
        frontend, label="frontend subgraph version")
    facts["frontendProjectFormat"] = _search(
        r'export const PROJECT_FORMAT_VERSION = "([^"]+)";',
        frontend, label="frontend project format")
    facts["frontendHttpApi"] = _search(
        r'export const HTTP_API_VERSION = "([^"]+)";',
        frontend, label="frontend HTTP API version")
    facts["frontendModuleCount"] = int(_search(
        r'export const PRODUCTION_MODULE_COUNT = ([0-9]+);',
        frontend, label="frontend module count"))

    changelog = _read(ROOT / "CHANGELOG.md")
    facts["changelogRelease"] = re.search(
        rf"^## {re.escape(facts['release'])}\b", changelog, re.MULTILINE) is not None
    facts["versioningDocRelease"] = re.search(
        rf"^\|\s*ANAE 产品 / Python SDK 发行版\s*\|\s*\*\*{re.escape(facts['release'])}\*\*",
        _read(ROOT / "docs" / "versioning.md"), re.MULTILINE) is not None
    facts["sdkDocRelease"] = facts["release"] in _read(ROOT / "docs" / "python-sdk.md")
    facts["docsPageUsesSharedVersion"] = (
        'from "./sdkVersion.ts"' in _read(DOCS_DIR / "pythonSdkContent.ts")
        and "RELEASE_VERSION" in _read(DOCS_DIR / "PythonSdkDocsApp.vue"))
    return facts


def consistency_problems(facts: Dict[str, Any]) -> List[str]:
    """One message per version declaration that disagrees with its source."""

    release = str(facts["release"])
    problems: List[str] = []

    def expect(actual: Any, expected: Any, label: str) -> None:
        if actual != expected:
            problems.append(f"{label}: {actual!r} != {expected!r}")

    expect(facts["packageJson"], release, "package.json version")
    expect(facts["packageLock"], json.loads(_read(ROOT / "package.json"))["name"],
           "package-lock.json name")
    expect(facts["pyproject"], release, "pyproject.toml version")
    expect(facts["anae"], release, "anae.__version__")
    expect(facts["anaeSdk"], release, "anae_sdk.__version__")
    expect(facts["frontendReleaseFallback"], release, "sdkVersion.ts RELEASE_VERSION fallback")
    expect(facts["schema"], facts["schemaConst"],
           "schema file name vs $defs.SchemaVersion.const")
    expect(facts["schemaTitle"].rsplit(" ", 1)[-1], facts["schema"],
           "schema title version")
    expect(facts["anaeCore"], facts["schema"],
           "anae_core.__version__ vs SoundGraph schema")
    expect(facts["frontendSchema"], facts["schema"], "sdkVersion.ts SOUNDGRAPH_SCHEMA_VERSION")
    expect(facts["subgraphDefinition"], "0.3.0", "authoring.py subgraph schemaVersion")
    expect(facts["subgraphDefinitionPlain"], facts["schema"],
           "authoring.py plain subgraph schemaVersion vs SoundGraph schema")
    expect(facts["frontendSubgraphDefinition"], facts["subgraphDefinition"],
           "sdkVersion.ts SUBGRAPH_DEFINITION_VERSION")
    expect(facts["frontendProjectFormat"], facts["projectFormat"],
           "sdkVersion.ts PROJECT_FORMAT_VERSION")
    expect(facts["frontendHttpApi"], facts["httpApi"], "sdkVersion.ts HTTP_API_VERSION")
    expect(facts["httpApiClient"], [facts["httpApi"]],
           "anae-api-client base path vs HTTP API version")
    expect(facts["frontendModuleCount"], facts["moduleDefinitions"],
           "sdkVersion.ts PRODUCTION_MODULE_COUNT")
    expect(facts["moduleIds"], 27, "production module id count")
    if not facts["changelogRelease"]:
        problems.append(f"CHANGELOG.md has no '## {release}' section")
    if not facts["versioningDocRelease"]:
        problems.append(f"docs/versioning.md does not list {release} as the release version")
    if not facts["sdkDocRelease"]:
        problems.append(f"docs/python-sdk.md does not mention {release}")
    if not facts["docsPageUsesSharedVersion"]:
        problems.append("the Python SDK doc page does not read the shared version module")
    return problems


def stale_version_mentions(facts: Dict[str, Any]) -> List[str]:
    """Version strings that would mislead a reader if they survived a bump."""

    release = str(facts["release"])
    problems: List[str] = []
    if re.search(r'docs-version-pill">v[0-9]', _read(DOCS_DIR / "PythonSdkDocsApp.vue")):
        problems.append("PythonSdkDocsApp.vue hardcodes the version pill")
    if re.search(r'hero-badge primary">anae [0-9]', _read(DOCS_DIR / "PythonSdkDocsApp.vue")):
        problems.append("PythonSdkDocsApp.vue hardcodes the hero version badge")
    expected_wheel = f"anae_sdk-{release}-py3-none-any.whl"
    for name in ("docs/python-sdk.md", "apps/anae-editor/src/docs/pythonSdkContent.ts",
                 "README.md"):
        path = ROOT / name
        if not path.exists():
            continue
        for wheel in set(re.findall(r"anae_sdk-([0-9.]+)-py3-none-any\.whl", _read(path))):
            if f"anae_sdk-{wheel}-py3-none-any.whl" != expected_wheel:
                problems.append(f"{name} names the stale wheel anae_sdk-{wheel}-...")
    return problems


def check() -> Tuple[Dict[str, Any], List[str]]:
    facts = declared_versions()
    return facts, consistency_problems(facts) + stale_version_mentions(facts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the facts as JSON")
    arguments = parser.parse_args()
    try:
        facts, problems = check()
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"version check could not read a declaration: {error}", file=sys.stderr)
        return 2
    if arguments.json:
        print(json.dumps({"facts": facts, "problems": problems},
                         ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for key in sorted(facts):
            print(f"{key}: {facts[key]}")
        print()
        if problems:
            for problem in problems:
                print(f"FAIL {problem}")
        else:
            print("OK all declared versions agree")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
