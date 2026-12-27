#!/usr/bin/env python3

import argparse
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

# The code is not pure ElementTree, as doing would not guarantee reordering of elements.
# Therefore the regular expression approach in various places, making the code, unfortuntely,
# less clean.


TAG_BOUNDARY_CHARS = (" ", "\t", "\n", "\r", ">", "/")


def wpid_argument(value):
    """Normalize a WPID argument (e.g. 'wp1234' or 'WP1234') to 'WP1234'."""
    wpid = value.strip().upper()
    if not (wpid.startswith("WP") and wpid[2:].isdigit()):
        raise argparse.ArgumentTypeError(
            f"expected a WPID like 'WP1234', got {value!r}"
        )
    return wpid


def gpml_files_for_wpids(repo_dir, wpids):
    files = []
    for wpid in wpids:
        path = repo_dir / "pathways" / wpid / f"{wpid}.gpml"
        if not path.is_file():
            raise ValueError(f"No GPML file found for {wpid}: {path}")
        files.append(path)
    return files


def locally_changed_gpml_files(repo_dir, editors=None):
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all", "--", "pathways"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    )

    files = []
    for line in result.stdout.splitlines():
        path_text = line[3:]
        if " -> " in path_text:
            path_text = path_text.split(" -> ", 1)[1]
        path = repo_dir / path_text
        if path.suffix != ".gpml" or not path.is_file():
            continue
        # "M ": modified in the index, with no further changes in the working tree
        if line[:2] == "M " and has_updated_attributes(repo_dir, path, path_text, editors):
            print(f"skipping {path}: attributes already updated and staged")
            continue
        files.append(path)
    return files


def has_updated_attributes(repo_dir, path, path_text, editors=None):
    """Check if Version, Last-Modified, and Author are already updated relative to HEAD.

    Author only needs to list the given editors: it does not change when an editor
    already was an author.
    """
    head_content = subprocess.run(
        ["git", "show", f"HEAD:{path_text}"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    old = parse_pathway_tag(head_content, path)[2]
    new = parse_pathway_tag(path.read_bytes().decode("utf-8"), path)[2]

    timestamp = new.get("Last-Modified")
    if timestamp == old.get("Last-Modified") or new.get("Version") == old.get("Version"):
        return False
    if new.get("Version") != f"{path.stem}_r{timestamp}":
        return False
    if editors:
        names = parse_author_list(new.get("Author", "[]"), path)
        return all(editor in names for editor in editors)
    return True


def find_pathway_tag_span(content, path):
    start = content.find("<Pathway")
    while start != -1:
        after_name = start + len("<Pathway")
        if after_name < len(content) and content[after_name] in TAG_BOUNDARY_CHARS:
            break
        start = content.find("<Pathway", start + 1)
    if start == -1:
        raise ValueError(f"No root Pathway element found in {path}")

    end = content.find(">", start)
    if end == -1:
        raise ValueError(f"No root Pathway element found in {path}")
    return start, end + 1


def parse_pathway_tag(content, path):
    """Return the start and end of the root Pathway tag, and the tag as an element."""
    start, end = find_pathway_tag_span(content, path)
    try:
        return start, end, ET.fromstring(content[start:end] + "</Pathway>")
    except ET.ParseError as e:
        raise ValueError(f"Could not parse root Pathway element in {path}: {e}")


def parse_author_list(value, path):
    if not (value.startswith("[") and value.endswith("]")):
        raise ValueError(f"Unexpected Author value in {path}: {value}")
    inner = value[1:-1].strip()
    if not inner:
        return []
    return [name.strip() for name in inner.split(",")]


def add_missing_editors(pathway_element, editors, path):
    author_value = pathway_element.get("Author")
    if author_value is None:
        raise ValueError(f"No Author attribute found in {path}")

    names = parse_author_list(author_value, path)
    changed = False
    for editor in editors:
        if editor not in names:
            names.append(editor)
            changed = True

    if changed:
        pathway_element.set("Author", "[" + ", ".join(names) + "]")
    return changed


ATTRIBUTE_TIMESTAMP_FORMAT = "%Y%m%d%H%M%S"
GIT_TIMESTAMP_FORMAT = "%a %b %d %H:%M:%S %Y %z"


def timestamp_argument(value):
    """Accept a git log date or a bare YYYYMMDDHHMMSS; return the attribute format.

    The wall-clock time as written is kept; the UTC offset of a git log date is dropped.
    """
    value = value.strip()
    for fmt in (GIT_TIMESTAMP_FORMAT, ATTRIBUTE_TIMESTAMP_FORMAT):
        try:
            return datetime.strptime(value, fmt).strftime(ATTRIBUTE_TIMESTAMP_FORMAT)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(
        f"expected a git log date like 'Mon Mar 16 06:18:57 2026 +0100' "
        f"or YYYYMMDDHHMMSS, got {value!r}"
    )


def update_pathway_attributes(path, editors=None, timestamp=None):
    content = path.read_bytes().decode("utf-8")
    start, end, pathway_element = parse_pathway_tag(content, path)

    if pathway_element.tag.startswith("{"):
        ET.register_namespace("", pathway_element.tag[1:pathway_element.tag.index("}")])

    old_version = pathway_element.get("Version")
    if old_version is None:
        raise ValueError(f"No Version attribute found in {path}")
    prefix, sep, old_timestamp = old_version.partition("_r")
    if not sep or not prefix.startswith("WP") or not prefix[2:].isdigit() or not old_timestamp.isdigit():
        raise ValueError(f"Unexpected Version value in {path}: {old_version}")

    expected_wpid = path.stem
    if not (expected_wpid.startswith("WP") and expected_wpid[2:].isdigit()):
        raise ValueError(f"Unexpected filename, expected a WPID (e.g. WP1234.gpml): {path}")
    if prefix != expected_wpid:
        print(
            f"fixing {path}: Version WPID {prefix!r} does not match filename WPID "
            f"{expected_wpid!r}"
        )
        prefix = expected_wpid

    if pathway_element.get("Last-Modified") is None:
        raise ValueError(f"No Last-Modified attribute found in {path}")

    editors_changed = False
    if editors:
        editors_changed = add_missing_editors(pathway_element, editors, path)

    if timestamp is None:
        timestamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y%m%d%H%M%S")
    version = f"{prefix}{sep}{timestamp}"
    if old_version == version and pathway_element.get("Last-Modified") == timestamp and not editors_changed:
        return

    pathway_element.set("Version", version)
    pathway_element.set("Last-Modified", timestamp)

    updated_tag = ET.tostring(pathway_element, encoding="unicode")
    assert updated_tag.endswith(" />")
    updated_tag = updated_tag[:-len(" />")] + ">"

    updated_content = content[:start] + updated_tag + content[end:]
    path.write_bytes(updated_content.encode("utf-8"))
    print(f"updated {path}: {version}, Last-Modified={timestamp}")


def main():
    parser = argparse.ArgumentParser(
        description="Update timestamps in locally changed GPML pathway files. Files for "
        "which the updated attributes are already staged are skipped, unless --wpid is used."
    )
    parser.add_argument(
        "--editor",
        nargs="+",
        metavar="NAME",
        help="editor name(s) to add to the Author attribute if not already present",
    )
    parser.add_argument(
        "--wpid",
        nargs="+",
        type=wpid_argument,
        metavar="WPID",
        help="WikiPathways ID(s) (e.g. WP1234) to update, instead of the locally changed "
        "GPML files under pathways/",
    )
    parser.add_argument(
        "--timestamp",
        type=timestamp_argument,
        metavar="TIMESTAMP",
        help="timestamp to use for Last-Modified (and the Version suffix) instead of the "
        "file modification time, as a git log date (e.g. 'Mon Mar 16 06:18:57 2026 +0100', "
        "converted to 20260316061857) or directly as YYYYMMDDHHMMSS",
    )
    args = parser.parse_args()
    repo_dir = Path.cwd()

    if args.wpid:
        paths = gpml_files_for_wpids(repo_dir, args.wpid)
    else:
        paths = locally_changed_gpml_files(repo_dir, editors=args.editor)

    for path in paths:
        update_pathway_attributes(path, editors=args.editor, timestamp=args.timestamp)


if __name__ == "__main__":
    main()
