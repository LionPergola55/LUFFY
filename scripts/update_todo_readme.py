#!/usr/bin/env python3
"""Synchronize README TODO entries with main-to-dev Python changes.

The README is the baseline. Only TODO additions, removals, and line moves in
Python files changed between origin/main and HEAD are applied.
"""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd()))
README = ROOT / "README.md"
TITLE = "### 📝 Complete TODO List"
ENTRY_RE = re.compile(
    r"^- \[ \] \*\*(?P<path>.+):(?P<line>\d+)\*\* - (?P<desc>.*)$"
)


def run_git(args, check=True):
    proc = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        text=True,
        errors="replace",
        capture_output=True,
    )
    if check and proc.returncode != 0:
        raise SystemExit(
            f"git {' '.join(args)} failed ({proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def normalize_text(text):
    text = text.strip()
    text = re.sub(r"^TODO\s*:?\s*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def scan_todos(text):
    todos = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = re.search(r"#\s*(TODO\b.*)", line)
        if not match:
            continue
        description = normalize_text(match.group(1))
        if description:
            todos.append({"line": line_number, "desc": description})
    return todos


def pair_todos(old_todos, new_todos):
    used_new = set()
    pairs = []
    for old_index, old_todo in enumerate(old_todos):
        for new_index, new_todo in enumerate(new_todos):
            if new_index in used_new:
                continue
            if normalize_text(old_todo["desc"]) == normalize_text(new_todo["desc"]):
                used_new.add(new_index)
                pairs.append((old_index, new_index))
                break

    matched_old = {old_index for old_index, _ in pairs}
    removed = [todo for index, todo in enumerate(old_todos) if index not in matched_old]
    added = [todo for index, todo in enumerate(new_todos) if index not in used_new]
    return pairs, removed, added


def format_entry(entry):
    return f"- [ ] **{entry['path']}:{entry['line']}** - {entry['desc']}"


def main():
    if not README.exists():
        raise SystemExit(f"README not found: {README}")

    python_files = [
        path
        for path in run_git(["ls-files", "*.py"]).splitlines()
        if path.endswith(".py")
    ]
    current_todo_count = 0
    for relative_path in python_files:
        current_todo_count += len(
            scan_todos((ROOT / relative_path).read_text(encoding="utf-8", errors="replace"))
        )
    print(
        f"Scanned {len(python_files)} tracked .py files; "
        f"{current_todo_count} TODO marker(s) found in the checked-out tree."
    )

    diff_output = run_git(
        ["diff", "--name-status", "-M", "origin/main...HEAD", "--", "*.py"]
    )

    plans = {}
    for raw_line in diff_output.splitlines():
        if not raw_line.strip():
            continue

        parts = raw_line.split("\t")
        status = parts[0][0]
        if status == "D":
            old_path, new_path = parts[1], None
        elif status in ("A", "M"):
            old_path = new_path = parts[1]
        elif status in ("R", "C"):
            old_path, new_path = parts[1], parts[2]
        else:
            continue

        old_text = run_git(["show", f"origin/main:{old_path}"]) if old_path else ""
        new_text = run_git(["show", f"HEAD:{new_path}"]) if new_path else ""
        old_todos = scan_todos(old_text)
        new_todos = scan_todos(new_text)
        pairs, removed, added = pair_todos(old_todos, new_todos)

        plan = {
            "old_path": old_path,
            "new_path": new_path or old_path,
            "deleted": status == "D",
            "line_map": {
                old_todos[old_index]["line"]: new_todos[new_index]["line"]
                for old_index, new_index in pairs
            },
            "remove_descs": {normalize_text(item["desc"]) for item in removed},
            "added": added,
        }
        plans[old_path or new_path] = plan

    if not plans:
        print("No Python file changes between origin/main and HEAD; README unchanged.")
        return

    readme_text = README.read_text(encoding="utf-8")
    lines = readme_text.splitlines(keepends=True)

    title_index = None
    for index, line in enumerate(lines):
        if line.strip() == TITLE:
            title_index = index
            break
    if title_index is None:
        raise SystemExit(f"Required section title not found: {TITLE}")

    section_end = len(lines)
    for index in range(title_index + 1, len(lines)):
        if lines[index].startswith("## "):
            section_end = index
            break
    if section_end == len(lines):
        raise SystemExit("Could not find the heading following the TODO section.")

    entries = []
    for raw_line in lines[title_index + 1:section_end]:
        if not raw_line.strip():
            continue
        match = ENTRY_RE.match(raw_line.rstrip("\r\n"))
        if not match:
            raise SystemExit(f"Unrecognized TODO list line: {raw_line!r}")
        entries.append(
            {
                "path": match.group("path"),
                "line": int(match.group("line")),
                "desc": match.group("desc"),
            }
        )

    for entry in entries:
        plan = plans.get(entry["path"])
        if plan is None:
            continue

        if plan["deleted"]:
            entry["_remove"] = True
            continue

        if normalize_text(entry["desc"]) in plan["remove_descs"]:
            entry["_remove"] = True
            continue

        entry["path"] = plan["new_path"]
        if entry["line"] in plan["line_map"]:
            entry["line"] = plan["line_map"][entry["line"]]

    entries = [entry for entry in entries if not entry.get("_remove")]

    existing_keys = {
        (entry["path"], normalize_text(entry["desc"])) for entry in entries
    }
    for plan in plans.values():
        for added_todo in plan["added"]:
            path = plan["new_path"]
            key = (path, normalize_text(added_todo["desc"]))
            if key not in existing_keys:
                entries.append(
                    {
                        "path": path,
                        "line": added_todo["line"],
                        "desc": added_todo["desc"],
                    }
                )
                existing_keys.add(key)

    entries.sort(
        key=lambda entry: (
            entry["path"],
            entry["line"],
            normalize_text(entry["desc"]),
        )
    )

    body = "\n".join(format_entry(entry) for entry in entries)
    updated_text = (
        "".join(lines[:title_index])
        + TITLE
        + "\n\n"
        + body
        + "\n\n"
        + "".join(lines[section_end:])
    )
    README.write_text(updated_text, encoding="utf-8")

    print(f"Updated README.md with {len(entries)} TODO entries.")
    for entry in entries:
        print(format_entry(entry))


if __name__ == "__main__":
    main()
