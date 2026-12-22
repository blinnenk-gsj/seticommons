"""Merge only exact, independently reviewed public SETI Commons submissions.

Run from trusted main on a schedule. Inspect Git objects as data, never check out
a PR, and never give the GitHub token to the scientific service or to Git.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

REPO = "torlakciksahin/seticommons"
SITE = "https://seticommons.org"
PATH = re.compile(rb"A\x00research/submissions/C-([0-9]{5,18})\.json\x00")


def github(path, body=None):
    cmd = ["gh", "api", f"repos/{REPO}/{path}"]
    if body is not None:
        cmd += ["--method", "PUT", "--input", "-"]
    try:
        return json.loads(subprocess.check_output(
            cmd, input=json.dumps(body).encode() if body is not None else None, timeout=35))
    except subprocess.CalledProcessError:
        print(f"GitHub API failed on {path.split('?')[0]}", flush=True)
        raise


def site(cid, name):
    url = f"{SITE}/contributions/{cid}/{name}.json"
    with urllib.request.urlopen(url, timeout=15) as response:
        if response.url != url or response.headers.get_content_type() != "application/json":
            raise ValueError("Unexpected public record response")
        raw = response.read(1048577)
        if len(raw) > 1048576:
            raise ValueError("Record too large")
        return raw


def inspect_tree(git, head, base):
    # GitHub can retain refs/pull/N/merge from an older main. Compute the
    # prospective tree from the exact two live refs without a checkout.
    if (git("rev-parse", "refs/heads/target").strip().decode() != base or
            git("rev-parse", "refs/heads/submission").strip().decode() != head):
        raise ValueError("The PR or target branch changed")
    tree = git("merge-tree", "--write-tree", base, head).strip().decode()
    if not re.fullmatch("[0-9a-f]{40}", tree):
        raise ValueError("Unexpected merge result")
    change = git("diff", "--no-renames", "--name-status", "-z", base, tree)
    match = PATH.fullmatch(change)
    if not match:
        raise ValueError("Expected one new submission")
    cid = int(match[1])
    path = f"research/submissions/C-{cid:05d}.json"
    if not cid or match[1].decode() != f"{cid:05d}":
        raise ValueError("Noncanonical submission ID")
    for rev in (tree, head):
        if not git("ls-tree", rev, "--", path).startswith(b"100644 blob "):
            raise ValueError("Expected a regular file")
        if int(git("cat-file", "-s", rev + ":" + path)) > 1048576:
            raise ValueError("Oversized file")
    raw = git("show", head + ":" + path)
    if git("show", tree + ":" + path) != raw:
        raise ValueError("Merge changes the record")
    return cid, raw


def read_tree(pr, main):
    # Use a temporary bare repository. Fetch history for the merge base, skipping blobs.
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    with tempfile.TemporaryDirectory() as root:
        def git(*args):
            return subprocess.check_output(["git", "-C", root, *args], env=env, timeout=60)
        git("init", "--bare", "-q")
        git("remote", "add", "origin", f"https://github.com/{REPO}.git")
        git("fetch", "--quiet", "--filter=blob:none", "--no-tags", "origin",
            "refs/heads/main:refs/heads/target",
            f"refs/pull/{int(pr['number'])}/head:refs/heads/submission")
        return inspect_tree(git, pr["head"]["sha"], main)


def workflow_gap(head, main):
    """Only recover PRs predating a workflow edit on the target branch."""
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (head, main)):
        raise ValueError("Expected commit hashes")
    comparison = github(f"compare/{head}...{main}")
    return comparison["ahead_by"] > 0 and comparison["behind_by"] == 1 and any(
        f["filename"].startswith(".github/workflows/") for f in comparison["files"])


def process(number, apply=False, identity_only=False, *, recovery=False):
    path = f"pulls/{int(number)}"
    pr = github(path)
    user = pr["user"]["login"].lower()
    if (pr["state"] != "open" or (pr["draft"] and not identity_only) or pr["base"]["ref"] != "main"
            or pr["base"]["repo"]["full_name"].lower() != REPO
            or not pr["head"].get("repo") or pr["head"]["repo"]["owner"]["login"].lower() != user
            or pr["head"]["user"]["login"].lower() != user or pr["changed_files"] != 1
            or pr["commits"] != 1 or pr["deletions"]):
        return "manual"
    files = github(path + "/files?per_page=2")
    if (len(files) != 1 or files[0]["status"] != "added"
            or not re.fullmatch(r"research/submissions/C-[0-9]{5,18}\.json", files[0]["filename"])):
        return "manual"
    cid = int(files[0]["filename"].split("-")[-1][:-5])
    ident = f"C-{cid:05d}"
    if files[0]["filename"] != f"research/submissions/{ident}.json":
        return "manual"
    raw = site(cid, "submission")
    record = json.loads(raw)
    if (record["github"].lower() != user or record["id"] != ident
            or files[0]["sha"] != hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()):
        return "mismatch"
    if identity_only:
        return "identity verified"

    def ready():
        gate = json.loads(site(cid, "merge"))
        return (gate["id"] == ident and gate["github"].lower() == user
                and gate["sha256"] == hashlib.sha256(raw).hexdigest() and gate["state"] == "ready")
    if not ready():
        return "awaiting independent checks"
    if pr.get("mergeable") is None or pr.get("mergeable_state") == "unknown":
        return "calculating"
    if pr.get("mergeable") is not True or pr.get("mergeable_state") != "clean":
        return "waiting for GitHub"
    head = pr["head"]["sha"]
    commit = github("commits/" + head)
    if (commit.get("author") or {}).get("login", "").lower() != user:
        return "manual attribution check"
    reviews = github(path + "/reviews?per_page=100")
    if len(reviews) >= 100 or any(r["state"] == "CHANGES_REQUESTED" for r in reviews):
        return "changes requested"
    # The PR base SHA can still point at the commit from when it was opened.
    # Check the current main tip before computing the merge and again before writing.
    main = github("git/ref/heads/main")["object"]["sha"]
    if recovery and not workflow_gap(head, main):
        return "handled by Actions"
    if read_tree(pr, main) != (cid, raw):
        return "mismatch"
    if not apply:
        return "ready"
    if recovery and github("branches/main")["protected"] is not False:
        return "protected branch"
    live = github(path)
    if (github("git/ref/heads/main")["object"]["sha"] != main or live["base"]["ref"] != "main"
            or live["state"] != "open" or live["draft"] or live["head"]["sha"] != head
            or live.get("mergeable") is not True or live.get("mergeable_state") != "clean" or not ready()):
        return "recheck next run"
    try:
        result = github(path + "/merge", {"sha": head, "merge_method": "squash",
            "commit_title": f"Archive reviewed SETI Commons submission {ident} (#{number})",
            "commit_message": f"{SITE}/contributions/{cid}"})
    except subprocess.CalledProcessError as e:
        error = json.loads(e.output or b"{}")
        if (not recovery and error.get("message") == "Resource not accessible by integration"
                and workflow_gap(head, main)):
            return "deferred to maintainer recovery (workflow changed)"
        raise
    if not result.get("merged"):
        raise RuntimeError("GitHub did not merge")
    return "merged"


def run_one(number, apply, **options):
    # A merge invalidates GitHub's cached mergeability on the other PRs.
    # Repeat the full read-only checks before any write, never retry a PUT.
    state = process(number, apply, **options)
    for delay in (2, 4, 8, 12):
        if state != "calculating":
            break
        time.sleep(delay)
        state = process(number, apply, **options)
    return state


def targets(selection):
    if selection:
        if not re.fullmatch(r"[1-9][0-9]{0,8}(,[1-9][0-9]{0,8}){0,19}", selection):
            raise SystemExit("Expected up to 20 comma-separated PR numbers")
        return list(dict.fromkeys(map(int, selection.split(","))))
    # Capture the list before merging so page boundaries cannot shift under us.
    numbers = []
    for page in range(1, 11):
        pulls = github(f"pulls?state=open&base=main&sort=created&direction=asc&per_page=100&page={page}")
        numbers.extend(int(pr["number"]) for pr in pulls)
        if len(pulls) < 100:
            break
    return list(dict.fromkeys(numbers))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--recover-stale", action="store_true",
                        help="local maintainer only, restrict to submissions behind workflow edits")
    parser.add_argument("--check", type=int)
    args = parser.parse_args()
    if args.check is not None:
        state = process(args.check, identity_only=True)
        print(state)
        if state != "identity verified":
            raise SystemExit(1)
        return
    if args.recover_stale:
        if os.getenv("GITHUB_ACTIONS") or os.getenv("CI") or os.getenv("GITHUB_REPOSITORY"):
            raise SystemExit("Recovery runs only on a trusted maintainer machine")
        if args.apply:
            login = subprocess.check_output(["gh", "api", "user", "--jq", ".login"], timeout=20)
            if login.decode().strip().lower() != REPO.split("/")[0]:
                raise SystemExit("Expected the repository owner")
    elif args.apply and (os.getenv("GITHUB_REPOSITORY") != REPO or os.getenv("GITHUB_REF") != "refs/heads/main"
                       or os.getenv("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch"}):
        raise SystemExit("Writes require a trusted main workflow")
    failures = 0
    selected = os.getenv("PR_NUMBERS", "")
    for n in targets(selected):
        try:
            state = run_one(n, args.apply, recovery=args.recover_stale)
            print(f"#{n}", state, flush=True)
            if selected and state != ("merged" if args.apply else "ready"):
                failures += 1
        except urllib.error.HTTPError as e:
            if selected or e.code != 404:
                failures += 1
            print(f"#{n} withheld (HTTP {e.code})")
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, RuntimeError) as e:
            failures += 1
            print(f"#{n} withheld ({type(e).__name__})")
    if failures:
        raise SystemExit("Some submissions need another check")


if __name__ == "__main__":
    main()
