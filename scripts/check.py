#!/usr/bin/env python3
"""Checks the packages changed in a pull request, before it can be merged.

For each changed packages/<name>/manifest.json it checks the manifest, who is changing it,
and, for every new version, downloads the code at that commit and makes sure it builds.

Environment:
  BASE_REF   the branch the pull request goes into, like origin/main
  PR_AUTHOR  the GitHub user who opened the pull request
  JABU       the jabu command (default: jabu)
  ARCHIVES   only for testing: a folder with <commit>.tar.gz files to use instead of GitHub
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

MAX_ARCHIVE = 5 * 1024 * 1024        # 5 MB compressed
MAX_UNPACKED = 20 * 1024 * 1024      # 20 MB unpacked
MAX_FILES = 1000
RESERVED = {"std", "jabu", "main", "test", "tests", "core", "lib", "jabu_modules"}
FIELDS = {"name", "description", "authors", "license", "repository", "keywords", "homepage", "icon", "versions"}
ICON = re.compile(r"[^\s]+\.(png|jpe?g|gif|webp|svg)", re.IGNORECASE)
MAX_ICON = 1024 * 1024               # 1 MB

NAME = re.compile(r"[a-z][a-z0-9_]{1,31}")
GITHUB_USER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
REPOSITORY = re.compile(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
COMMIT = re.compile(r"[0-9a-f]{40}")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Problems:
    def __init__(self, file):
        self.file = file
        self.items = []

    def add(self, message):
        self.items.append(message)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def load_json(text, problems):
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        problems.add(f"not valid JSON: {error}")
        return None
    if not isinstance(value, dict):
        problems.add("the manifest must be a JSON object")
        return None
    return value


def check_manifest(name, manifest, problems):
    for key in manifest:
        if key not in FIELDS:
            problems.add(f"unknown field '{key}' (allowed: {', '.join(sorted(FIELDS))})")

    if manifest.get("name") != name:
        problems.add(f"'name' must be '{name}', the name of the folder")
    if not NAME.fullmatch(name):
        problems.add("the name must have 2 to 32 characters: a-z, 0-9 and '_', starting with a letter")
    if name in RESERVED:
        problems.add(f"the name '{name}' is reserved")

    description = manifest.get("description")
    if not isinstance(description, str) or not 10 <= len(description) <= 200:
        problems.add("'description' must be text with 10 to 200 characters")

    authors = manifest.get("authors")
    if not isinstance(authors, list) or not 1 <= len(authors) <= 10:
        problems.add("'authors' must be a list with 1 to 10 people")
        authors = []
    for author in authors:
        if not isinstance(author, dict) or set(author) != {"name", "github"}:
            problems.add('each author must be { "name": "...", "github": "..." }')
            continue
        if not isinstance(author["name"], str) or not 1 <= len(author["name"]) <= 100:
            problems.add("each author needs a name")
        if not isinstance(author["github"], str) or not GITHUB_USER.fullmatch(author["github"]):
            problems.add(f"'{author['github']}' is not a GitHub user name")

    license_name = manifest.get("license")
    if not isinstance(license_name, str) or not 1 <= len(license_name) <= 50:
        problems.add("'license' must be the name of a license, like MIT")

    repository = manifest.get("repository")
    if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository):
        problems.add("'repository' must be a GitHub address like https://github.com/user/repo")

    keywords = manifest.get("keywords", [])
    if not isinstance(keywords, list) or len(keywords) > 10 or not all(
        isinstance(word, str) and 1 <= len(word) <= 30 for word in keywords
    ):
        problems.add("'keywords' must be a list of up to 10 short words")

    icon = manifest.get("icon")
    if icon is not None and (not isinstance(icon, str) or not icon.startswith("https://") or not ICON.fullmatch(icon)):
        problems.add("'icon' must be an https:// address of a .png, .jpg, .gif, .webp or .svg image")

    homepage = manifest.get("homepage")
    if homepage is not None and (not isinstance(homepage, str) or not homepage.startswith("https://")):
        problems.add("'homepage' must start with https://")

    versions = manifest.get("versions")
    if not isinstance(versions, list) or not versions:
        problems.add("'versions' must be a list with at least one version")
        return []
    seen = []
    for entry in versions:
        if not isinstance(entry, dict) or set(entry) != {"version", "commit"}:
            problems.add('each version must be { "version": "1.2.3", "commit": "..." }')
            continue
        version, commit = entry["version"], entry["commit"]
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            problems.add(f"'{version}' is not a version like 1.2.3")
            continue
        if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
            problems.add(f"the commit of {version} must be the full hash, with 40 characters")
            continue
        if seen and version_key(version) <= version_key(seen[-1]):
            problems.add(f"versions must go up: {version} comes after {seen[-1]}")
        seen.append(version)
    return versions


def check_changes(base, manifest, author, problems):
    """Who may change it, and that published versions stay the same."""
    if base is None:
        owners = {a.get("github", "").lower() for a in manifest.get("authors", []) if isinstance(a, dict)}
        if author.lower() not in owners:
            problems.add(f"you ({author}) must be one of the authors to publish a new package")
        return
    owners = {a.get("github", "").lower() for a in base.get("authors", []) if isinstance(a, dict)}
    if author.lower() not in owners:
        problems.add(f"only the authors of this package can change it, and {author} is not one of them")
    old = base.get("versions", [])
    new = manifest.get("versions", [])
    if new[: len(old)] != old:
        problems.add("published versions can't be changed or removed: only add new ones at the end")


def fetch_archive(repository, commit, problems):
    folder = os.environ.get("ARCHIVES")
    if folder:
        path = os.path.join(folder, commit + ".tar.gz")
        if not os.path.exists(path):
            problems.add(f"commit {commit[:12]} was not found")
            return None
        with open(path, "rb") as file:
            data = file.read(MAX_ARCHIVE + 1)
    else:
        owner, repo = REPOSITORY.fullmatch(repository).groups()
        url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/{commit}"
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                data = response.read(MAX_ARCHIVE + 1)
        except urllib.error.HTTPError as error:
            problems.add(f"could not download commit {commit[:12]} from {repository} ({error.code}). Is the repository public?")
            return None
        except urllib.error.URLError as error:
            problems.add(f"could not download {repository}: {error.reason}")
            return None
    if len(data) > MAX_ARCHIVE:
        problems.add("the code is bigger than 5 MB: keep big files (images, builds) out of the repository")
        return None
    return data


def unpack(data, folder, problems):
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
        members = archive.getmembers()
    except (tarfile.TarError, EOFError) as error:
        problems.add(f"the download is not a valid archive: {error}")
        return None
    files = [m for m in members if m.isfile()]
    if len(files) > MAX_FILES:
        problems.add(f"the package has {len(files)} files, more than {MAX_FILES}")
        return None
    if sum(m.size for m in files) > MAX_UNPACKED:
        problems.add("the package is bigger than 20 MB unpacked")
        return None
    for member in members:
        parts = member.name.split("/")
        if member.name.startswith("/") or ".." in parts:
            problems.add(f"unsafe path in the archive: {member.name}")
            return None
        if member.issym() or member.islnk():
            problems.add(f"links are not allowed in a package: {member.name}")
            return None
        if not (member.isfile() or member.isdir()):
            problems.add(f"unexpected entry in the archive: {member.name}")
            return None
    try:
        archive.extractall(folder, filter="data")
    except TypeError:  # Python before 3.12
        archive.extractall(folder)
    tops = [entry for entry in os.listdir(folder)]
    if len(tops) != 1:
        problems.add("unexpected archive layout")
        return None
    return os.path.join(folder, tops[0])


def seed_cache(cache):
    """Only for testing: puts the archives from ARCHIVES in jabu's download cache."""
    os.makedirs(cache, exist_ok=True)
    packages = os.path.join(ROOT, "packages")
    for name in os.listdir(packages):
        path = os.path.join(packages, name, "manifest.json")
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as file:
            for entry in json.load(file).get("versions", []):
                source = os.path.join(os.environ["ARCHIVES"], entry["commit"] + ".tar.gz")
                if os.path.exists(source):
                    target = f"{name}-{entry['version']}-{entry['commit'][:12]}.tar.gz"
                    shutil.copy(source, os.path.join(cache, target))


def run(command, folder, env, timeout):
    try:
        result = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"took more than {timeout} seconds"
    return result.returncode, (result.stdout + result.stderr).replace("\r\n", "\n")


def check_version(name, manifest, entry, problems):
    version, commit = entry["version"], entry["commit"]
    data = fetch_archive(manifest["repository"], commit, problems)
    if data is None:
        return
    with tempfile.TemporaryDirectory() as temp:
        code = unpack(data, os.path.join(temp, "code"), problems)
        if code is None:
            return

        info_path = os.path.join(code, "jabu.json")
        if not os.path.isfile(info_path):
            problems.add(f"{version}: the repository needs a jabu.json (create one with 'jabu init')")
            return
        try:
            with open(info_path, encoding="utf-8-sig") as file:
                info = json.load(file)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            problems.add(f"{version}: jabu.json is not valid JSON: {error}")
            return
        if not isinstance(info, dict):
            problems.add(f"{version}: jabu.json must be a JSON object")
            return
        if info.get("name") != name:
            problems.add(f"{version}: jabu.json says the name is '{info.get('name')}', but the package is '{name}'")
        if info.get("version") != version:
            problems.add(f"{version}: jabu.json says the version is '{info.get('version')}'")
        main = info.get("main", f"{name}.jabu")
        inside = isinstance(main, str) and os.path.realpath(os.path.join(code, main)).startswith(os.path.realpath(code) + os.sep)
        if not inside or not os.path.isfile(os.path.join(code, main)):
            problems.add(f"{version}: the main file '{main}' does not exist")
            return

        def inside_package(relative):
            if not isinstance(relative, str) or relative.startswith(("/", "\\")) or ".." in relative or ":" in relative:
                return None
            full = os.path.realpath(os.path.join(code, relative))
            return full if full.startswith(os.path.realpath(code) + os.sep) else None

        # the picture of the marketplace: an https address, or an image of the repository
        icon = info.get("icon")
        if icon is not None:
            if not isinstance(icon, str) or not ICON.fullmatch(icon):
                problems.add(f"{version}: 'icon' in jabu.json must be a .png, .jpg, .gif, .webp or .svg image")
            elif not icon.startswith("https://"):
                path = inside_package(icon)
                if path is None or not os.path.isfile(path):
                    problems.add(f"{version}: the icon '{icon}' is not in the repository")
                elif os.path.getsize(path) > MAX_ICON:
                    problems.add(f"{version}: the icon '{icon}' has more than 1 MB")

        # templates for "jabu init name:template": folders of the repository
        templates = info.get("templates", {})
        if not isinstance(templates, dict):
            problems.add(f"{version}: 'templates' in jabu.json must be an object, like {{\"bot\": \"./templates/bot/\"}}")
            templates = {}
        for template, folder in templates.items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", template):
                problems.add(f"{version}: the template name '{template}' must use only letters, numbers, - and _")
                continue
            path = inside_package(folder)
            if path is None or not os.path.isdir(path):
                problems.add(f"{version}: the template '{template}' points to '{folder}', which is not a folder of the repository")

        dependencies = info.get("dependencies", {})
        if not isinstance(dependencies, dict):
            problems.add(f"{version}: 'dependencies' in jabu.json must be an object")
            return
        for dependency, wanted in dependencies.items():
            path = os.path.join(ROOT, "packages", dependency, "manifest.json")
            if dependency == name:
                problems.add(f"{version}: a package can't depend on itself")
                continue
            if not os.path.isfile(path):
                problems.add(f"{version}: depends on '{dependency}', which is not in the registry")
                continue
            with open(path, encoding="utf-8") as file:
                known = [v.get("version") for v in json.load(file).get("versions", [])]
            if wanted not in known:
                problems.add(f"{version}: depends on {dependency} {wanted}, which does not exist")
        if problems.items:
            return

        env = dict(os.environ)
        env["JABU_REGISTRY"] = "file://" + os.path.join(ROOT, "packages").replace("\\", "/")
        env["HOME"] = os.path.join(temp, "home")
        if os.environ.get("ARCHIVES"):
            seed_cache(os.path.join(env["HOME"], ".jabu", "cache"))
        jabu = os.environ.get("JABU", "jabu")

        if dependencies:
            status, output = run([jabu, "install"], code, env, 120)
            if status != 0:
                problems.add(f"{version}: 'jabu install' failed:\n{output}")
                return
        status, output = run([jabu, "check", main], code, env, 120)
        if status != 0:
            problems.add(f"{version}: the code has errors:\n{output}")
            return

        tests = os.path.join(code, "tests")
        if os.path.isdir(tests):
            for test in sorted(os.listdir(tests)):
                if not test.endswith(".jabu"):
                    continue
                expected_path = os.path.join(tests, test[:-5] + ".out")
                if not os.path.isfile(expected_path):
                    continue
                status, output = run([jabu, "run", os.path.join("tests", test)], code, env, 60)
                with open(expected_path, encoding="utf-8") as file:
                    expected = file.read().replace("\r\n", "\n")
                if output != expected:
                    problems.add(f"{version}: tests/{test} printed something different from tests/{test[:-5]}.out")


def main():
    base_ref = os.environ.get("BASE_REF", "origin/main")
    author = os.environ.get("PR_AUTHOR", "")
    changed = git("diff", "--name-status", f"{base_ref}...HEAD")
    if changed.returncode != 0:
        print(changed.stderr, file=sys.stderr)
        return 1

    all_problems = []
    names = set()
    for line in changed.stdout.splitlines():
        status, *paths = line.split("\t")
        path = paths[-1]
        match = re.fullmatch(r"packages/([^/]+)/manifest\.json", path)
        problems = Problems(path)
        if match is None:
            problems.add("only packages/<name>/manifest.json can be changed in a package pull request")
        elif status.startswith("D"):
            problems.add("packages can't be deleted here: open an issue instead")
        else:
            names.add(match.group(1))
        if problems.items:
            all_problems.append(problems)

    for name in sorted(names):
        path = f"packages/{name}/manifest.json"
        problems = Problems(path)
        with open(os.path.join(ROOT, path), encoding="utf-8") as file:
            manifest = load_json(file.read(), problems)
        if manifest is not None:
            versions = check_manifest(name, manifest, problems)
            old = git("show", f"{base_ref}:{path}")
            base = json.loads(old.stdout) if old.returncode == 0 else None
            if not problems.items:
                check_changes(base, manifest, author, problems)
            if not problems.items:
                published = {v["version"] for v in (base or {}).get("versions", [])}
                for entry in versions:
                    if entry["version"] not in published:
                        print(f"Checking {name} {entry['version']}...")
                        check_version(name, manifest, entry, problems)
        all_problems.append(problems)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    lines = []
    failed = False
    for problems in all_problems:
        if problems.items:
            failed = True
            lines.append(f"### ✗ {problems.file}")
            for item in problems.items:
                print(f"::error file={problems.file}::{item.splitlines()[0]}")
                lines.append(f"- {item}" if "\n" not in item else f"- {item.splitlines()[0]}\n```\n{item.split(chr(10), 1)[1]}\n```")
        else:
            lines.append(f"### ✓ {problems.file}")
    if not all_problems:
        lines.append("No packages changed.")
    report = "\n".join(lines)
    print(report)
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(report + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
