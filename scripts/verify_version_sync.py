#!/usr/bin/env python3
"""Verify Blood toolchain and pump version synchronization across the repository.

Single sources of truth:
- Blood version: `workspace.blood` -> `toolchain: "X.Y.Z"`
- pump version:  `core/package.blood` -> `version: "X.Y.Z"`
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

SEMVER_RE = r"[0-9]+\.[0-9]+\.[0-9]+"

LIBRARY_PACKAGES = (
    "core",
    "ops",
    "auth_jwt",
    "store_redis",
)

MANIFEST_PATHS = (
    "core/package.blood",
    "ops/package.blood",
    "auth_jwt/package.blood",
    "store_redis/package.blood",
    "bench/middleware_bench/package.blood",
)


def read_text(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8")


def extract_single(
    errors: list[str],
    rel: str,
    text: str,
    pattern: str,
    label: str,
) -> str | None:
    matches = re.findall(pattern, text, flags=re.MULTILINE)
    if len(matches) != 1:
        errors.append(
            f"{rel}: expected exactly 1 {label} match, found {len(matches)} ({matches!r})"
        )
        return None
    return matches[0]


def check_exact_match(
    errors: list[str],
    rel: str,
    actual: str | None,
    expected: str,
    label: str,
) -> None:
    if actual is None:
        return
    if actual != expected:
        errors.append(
            f"{rel}: {label} mismatch (expected {expected!r}, got {actual!r})"
        )


def check_blood_mentions_in_readme(
    errors: list[str],
    rel: str,
    text: str,
    expected_blood: str,
) -> None:
    # Match active references such as Blood `v0.0.23`, Blood(`v0.0.23`), or Blood `0.0.23`.
    # Lines explicitly comparing against a prior release are excluded so history notes remain valid.
    blood_pat = re.compile(rf"Blood\s*\(?`v?({SEMVER_RE})`\)?")
    found_total = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        if re.search(r"대비|compared to|previously|\bvs\.?\s+v?\d+\.\d+\.\d+", line, re.IGNORECASE):
            continue
        for match in blood_pat.finditer(line):
            found_total += 1
            ver = match.group(1)
            if ver != expected_blood:
                errors.append(
                    f"{rel}:{lineno}: Blood version mismatch (expected {expected_blood!r}, got {ver!r})"
                )
    if found_total < 3:
        errors.append(
            f"{rel}: expected at least 3 active Blood version references, found {found_total}"
        )


def check_pump_install_tags_in_readme(
    errors: list[str],
    rel: str,
    text: str,
    expected_pump: str,
) -> None:
    tag_pat = re.compile(rf"github:mmmphyun/pump@v({SEMVER_RE})")
    matches = list(tag_pat.finditer(text))
    if len(matches) < 4:
        errors.append(
            f"{rel}: expected at least 4 github:mmmphyun/pump@vX.Y.Z install refs, found {len(matches)}"
        )
    for match in matches:
        ver = match.group(1)
        if ver != expected_pump:
            lineno = text.count("\n", 0, match.start()) + 1
            errors.append(
                f"{rel}:{lineno}: pump install tag mismatch (expected @v{expected_pump}, got @v{ver})"
            )


def check_all_matches(
    errors: list[str],
    rel: str,
    text: str,
    pattern: str,
    expected: str,
    label: str,
    min_count: int = 1,
) -> None:
    matches = list(re.finditer(pattern, text, flags=re.MULTILINE))
    if len(matches) < min_count:
        errors.append(
            f"{rel}: expected at least {min_count} {label} match(es), found {len(matches)}"
        )
    for match in matches:
        ver = match.group(1)
        if ver != expected:
            lineno = text.count("\n", 0, match.start()) + 1
            errors.append(
                f"{rel}:{lineno}: {label} mismatch (expected {expected!r}, got {ver!r})"
            )


def verify(root: pathlib.Path, allow_missing_en_readme: bool) -> list[str]:
    errors: list[str] = []

    ws_path = root / "workspace.blood"
    core_pkg_path = root / "core/package.blood"
    if not ws_path.is_file():
        return [f"missing SSOT file: {ws_path.as_posix()}"]
    if not core_pkg_path.is_file():
        return [f"missing SSOT file: {core_pkg_path.as_posix()}"]

    blood_ver = extract_single(
        errors,
        "workspace.blood",
        read_text(ws_path),
        rf'^\s*toolchain:\s*"({SEMVER_RE})"',
        "toolchain",
    )
    pump_ver = extract_single(
        errors,
        "core/package.blood",
        read_text(core_pkg_path),
        rf'^\s*version:\s*"({SEMVER_RE})"',
        "version",
    )
    if blood_ver is None or pump_ver is None:
        return errors

    # 1. Library and benchmark package manifests
    for rel in MANIFEST_PATHS:
        path = root / rel
        if not path.is_file():
            errors.append(f"{rel}: missing manifest file")
            continue
        actual = extract_single(
            errors,
            rel,
            read_text(path),
            rf'^\s*version:\s*"({SEMVER_RE})"',
            "package version",
        )
        check_exact_match(errors, rel, actual, pump_ver, "package version")

    # 2. Library VERSION constants (exactly one per package src directory)
    version_const_re = re.compile(rf'^pub\s+const\s+VERSION:\s*str\s*=\s*"({SEMVER_RE})"', re.MULTILINE)
    for pkg in LIBRARY_PACKAGES:
        src_dir = root / pkg / "src"
        if not src_dir.is_dir():
            errors.append(f"{pkg}/src: missing directory")
            continue
        found: list[tuple[str, str]] = []
        for blood_file in sorted(src_dir.glob("*.blood")):
            rel = blood_file.relative_to(root).as_posix()
            for m in version_const_re.finditer(read_text(blood_file)):
                found.append((rel, m.group(1)))
        if len(found) != 1:
            errors.append(
                f"{pkg}/src: expected exactly 1 `pub const VERSION: str`, found {len(found)} ({found!r})"
            )
            continue
        rel, ver = found[0]
        check_exact_match(errors, rel, ver, pump_ver, "VERSION constant")

    # 3. CI workflow Blood version
    ci_rel = ".github/workflows/ci.yml"
    ci_path = root / ci_rel
    if not ci_path.is_file():
        errors.append(f"{ci_rel}: missing file")
    else:
        actual = extract_single(
            errors,
            ci_rel,
            read_text(ci_path),
            rf'^\s*BLOOD_VERSION:\s*"({SEMVER_RE})"',
            "BLOOD_VERSION",
        )
        check_exact_match(errors, ci_rel, actual, blood_ver, "BLOOD_VERSION")

    # 4. CONTRIBUTING.md
    contrib_rel = "CONTRIBUTING.md"
    contrib_path = root / contrib_rel
    if not contrib_path.is_file():
        errors.append(f"{contrib_rel}: missing file")
    else:
        check_all_matches(
            errors,
            contrib_rel,
            read_text(contrib_path),
            rf"Blood\s+`v({SEMVER_RE})`",
            blood_ver,
            "Blood version",
        )

    # 5. Bug report issue template
    bug_rel = ".github/ISSUE_TEMPLATE/bug_report.yml"
    bug_path = root / bug_rel
    if not bug_path.is_file():
        errors.append(f"{bug_rel}: missing file")
    else:
        bug_text = read_text(bug_path)
        block = re.search(
            r"id:\s*blood_version\b.*?(?=^\s*-\s*type:|\Z)",
            bug_text,
            flags=re.MULTILINE | re.DOTALL,
        )
        if not block:
            errors.append(f"{bug_rel}: missing `id: blood_version` field block")
        else:
            actual = extract_single(
                errors,
                bug_rel,
                block.group(0),
                rf'^\s*placeholder:\s*"({SEMVER_RE})"',
                "blood_version placeholder",
            )
            check_exact_match(errors, bug_rel, actual, blood_ver, "blood_version placeholder")

    # 6. SECURITY.md
    sec_rel = "SECURITY.md"
    sec_path = root / sec_rel
    if not sec_path.is_file():
        errors.append(f"{sec_rel}: missing file")
    else:
        check_all_matches(
            errors,
            sec_rel,
            read_text(sec_path),
            rf"Blood\s*\(`v({SEMVER_RE})`\)",
            blood_ver,
            "Blood version",
        )

    # 7. bench/TARGETS.md
    targets_rel = "bench/TARGETS.md"
    targets_path = root / targets_rel
    if not targets_path.is_file():
        errors.append(f"{targets_rel}: missing file")
    else:
        check_all_matches(
            errors,
            targets_rel,
            read_text(targets_path),
            rf"Blood\s+`v({SEMVER_RE})`",
            blood_ver,
            "Blood version",
        )

    # 8. core/src/validate_fuzz_tests.blood
    fuzz_rel = "core/src/validate_fuzz_tests.blood"
    fuzz_path = root / fuzz_rel
    if not fuzz_path.is_file():
        errors.append(f"{fuzz_rel}: missing file")
    else:
        check_all_matches(
            errors,
            fuzz_rel,
            read_text(fuzz_path),
            rf"Blood\s+`v({SEMVER_RE})`",
            blood_ver,
            "Blood version",
        )

    # 9. README.md
    readme_rel = "README.md"
    readme_path = root / readme_rel
    if not readme_path.is_file():
        errors.append(f"{readme_rel}: missing file")
    else:
        readme_text = read_text(readme_path)
        check_blood_mentions_in_readme(errors, readme_rel, readme_text, blood_ver)
        check_pump_install_tags_in_readme(errors, readme_rel, readme_text, pump_ver)

    # 10. README.en.md
    readme_en_rel = "README.en.md"
    readme_en_path = root / readme_en_rel
    if not readme_en_path.is_file():
        if not allow_missing_en_readme:
            errors.append(f"{readme_en_rel}: missing file")
    else:
        readme_en_text = read_text(readme_en_path)
        check_blood_mentions_in_readme(errors, readme_en_rel, readme_en_text, blood_ver)
        check_pump_install_tags_in_readme(errors, readme_en_rel, readme_en_text, pump_ver)

    # 11. CHANGELOG.md latest release header
    cl_rel = "CHANGELOG.md"
    cl_path = root / cl_rel
    if not cl_path.is_file():
        errors.append(f"{cl_rel}: missing file")
    else:
        cl_text = read_text(cl_path)
        match = re.search(rf"^##\s*\[({SEMVER_RE})\]", cl_text, flags=re.MULTILINE)
        if not match:
            errors.append(f"{cl_rel}: missing `## [X.Y.Z]` release heading")
        else:
            check_exact_match(errors, cl_rel, match.group(1), pump_ver, "latest CHANGELOG release")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Blood and pump version synchronization.")
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent,
        help="Repository root directory.",
    )
    parser.add_argument(
        "--allow-missing-en-readme",
        action="store_true",
        help="Allow README.en.md to be absent before bilingual README rollout.",
    )
    args = parser.parse_args()
    errors = verify(args.root.resolve(), args.allow_missing_en_readme)
    if errors:
        print("FAIL version synchronization check:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    ws = read_text(args.root.resolve() / "workspace.blood")
    core_pkg = read_text(args.root.resolve() / "core/package.blood")
    blood_ver = re.search(rf'^\s*toolchain:\s*"({SEMVER_RE})"', ws, re.MULTILINE).group(1)
    pump_ver = re.search(rf'^\s*version:\s*"({SEMVER_RE})"', core_pkg, re.MULTILINE).group(1)
    print(f"PASS version sync: blood={blood_ver}, pump={pump_ver}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
