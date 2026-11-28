#!/usr/bin/env python3
"""Create a verified, local Git-history handoff from committed, reviewed objects."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import zipfile

# Commits verified during the historical import. Names alone never confer trust.
RETRO = ("2e1d81ca287c3c4c410095f73bc89f7da8fb20a3",
         "8e38c0322f82bc715fcc153cfc95ef9a2472a6f7",
         "57b2390157c821b8ec7166d3ddac585aeba60a21")
MEMBERS = ("wiki-goal.bundle","EVOLUTION.txt","REFS.json","RESTORE.md","SHA256SUMS")
SENSITIVE = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{30,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bxox[baprs]-[A-Za-z0-9-]{20,}|(?i:authorization:\s*bearer\s+)[A-Za-z0-9._~+/=-]{25,}")


def git(repo, *args, data=None):
    result = subprocess.run(["git","--no-replace-objects","-C",str(repo),*args],input=data,capture_output=True)
    if result.returncode:
        raise ValueError("Git command failed: "+args[0])
    return result.stdout


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,indent=2)+"\n"


def refs(repo):
    lines=git(repo,"for-each-ref","--format=%(refname) %(objectname)","refs/heads","refs/tags").decode().splitlines()
    return dict(line.split(" ",1) for line in lines)


def tree(repo, commit):
    files={}
    for row in git(repo,"ls-tree","-rz",commit).split(b"\0"):
        if not row:
            continue
        header, raw = row.split(b"\t",1)
        mode,kind,oid=header.decode().split()
        path=raw.decode("utf-8")
        if kind != "blob" or mode not in ("100644","100755") or any(ord(ch)<32 for ch in path):
            raise ValueError("Unsupported historical entry: "+repr(path))
        files[path]=oid
    return files


def denied(path):
    p=PurePosixPath(path.lower())
    dirs={"runs","run-output","private","private-inputs","logs","stage-evidence","raw-logs","receipts",
          ".ssh",".aws",".codex","secrets","__pycache__",".venv"}
    files={"auth.json","credentials.json","token.json","ready.json","runner.stdout","runner.stderr"}
    return (bool(set(p.parts[:-1])&dirs) or p.name in files or p.name==".env" or p.name.startswith(".env.")
            or re.search(r"\.(sqlite3?|db)(?:$|[-.])|\.(pem|key|p12|pfx|log|token|pyc|bundle|tar|gz|zip)$",
                         p.name) is not None)


def scan(data, label):
    if SENSITIVE.search(data):
        raise ValueError("Potential secret in "+label+"; matched content withheld")


def inventory(repo):
    targets=refs(repo)
    if not targets:
        raise ValueError("No local branches or tags")
    if git(repo,"rev-parse","--is-shallow-repository").strip()!=b"false":
        raise ValueError("Complete ancestor history is required")
    heads={ref:git(repo,"rev-parse",oid+"^{commit}").decode().strip() for ref,oid in targets.items()}
    commits=git(repo,"rev-list","--stdin",data=("\n".join(set(heads.values()))+"\n").encode()).decode().splitlines()
    trusted=set()
    mirror={}
    for oid in RETRO:
        if oid in commits:
            tf=tree(repo,oid)
            trusted.update(tf.items())
            prefix="frozen-base/wiki-memory/eval/"
            mirror.update({p[len(prefix):]:v for p,v in tf.items() if p.startswith(prefix)})
    fresh=set()
    blobs={}
    for commit in commits:
        scan(git(repo,"cat-file","commit",commit),"commit "+commit)
        for path,oid in tree(repo,commit).items():
            if (path,oid) in trusted:
                continue
            # A new validation lane can vendor an exact, already reviewed public release file.
            m=re.fullmatch(r"validation/[A-Za-z0-9._-]+/eval/(.+)",path)
            if m and mirror.get(m.group(1))==oid:
                continue
            if denied(path):
                raise ValueError("Blocked tracked path in reachable history: "+path)
            if oid not in blobs:
                raw=git(repo,"cat-file","blob",oid)
                if b"\0" in raw:
                    raise ValueError("Unreviewed binary object in "+path)
                scan(raw,path)
                blobs[oid]=sha(raw)
            fresh.add((path,blobs[oid]))
    for ref,oid in targets.items():
        if ref.startswith("refs/tags/"):
            while git(repo,"cat-file","-t",oid).strip()==b"tag":
                raw=git(repo,"cat-file","tag",oid)
                scan(raw,ref)
                oid=raw.splitlines()[0].decode().split()[1]
    return {"format":"wiki-goal-export-allowlist/1","entries":[{"path":p,"sha256":h} for p,h in sorted(fresh)]}, targets


def pack(repo, allow, result_file, result_ref, out):
    if out.exists():
        raise ValueError("Use a new output directory")
    catalog,before=inventory(repo)
    if json.loads(allow.read_bytes())!=catalog:
        raise ValueError("Reviewed inventory differs from reachable objects; review an updated inventory")
    branch=git(repo,"symbolic-ref","--short","HEAD").decode().strip()
    selected=git(repo,"rev-parse","--verify",result_ref+"^{commit}").decode().strip()
    branch_tip=before["refs/heads/"+branch]
    if git(repo,"merge-base",selected,branch_tip).decode().strip()!=selected:
        raise ValueError("Selected result commit must be reachable from the active branch")
    current=tree(repo,selected)
    if result_file not in current:
        raise ValueError("The named result is not committed at the selected ref")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".wiki-evolution-") as tmp:
        tmp=Path(tmp);delivery=tmp/"deliver";delivery.mkdir()
        bundle=delivery/"wiki-goal.bundle"
        git(repo,"bundle","create",str(bundle),"--branches","--tags","HEAD")
        git(repo,"bundle","verify",str(bundle))
        encoded=git(repo,"bundle","list-heads",str(bundle)).decode().splitlines()
        advertised={ref:oid for oid,ref in (line.split(" ",1) for line in encoded)}
        expected={**before,"HEAD":before["refs/heads/"+branch]}
        if advertised!=expected or refs(repo)!=before:
            raise ValueError("Local refs moved while building the package")
        mirror=tmp/"mirror.git"
        git(tmp,"clone","--quiet","--mirror",str(bundle),str(mirror))
        git(mirror,"fsck","--full","--strict","--no-reflogs")
        if refs(mirror)!=before:
            raise ValueError("Mirror clone failed to preserve every branch and tag")
        clean=tmp/"clean"
        git(tmp,"clone","--quiet","--branch",branch,str(bundle),str(clean))
        if git(clean,"status","--porcelain") or git(clean,"rev-parse","HEAD").decode().strip()!=expected["HEAD"]:
            raise ValueError("Default checkout was not clean and identical")
        result_bytes=git(clean,"show",selected+":"+result_file)
        proof={"branch":branch,"head":expected["HEAD"],"refs":before,
               "selected_result":{"commit":selected,"path":result_file,"sha256":sha(result_bytes)},
               "reviewed_delta_sha256":sha(canonical(catalog).encode()),
               "checked":"git bundle verify; independent mirror refs and git fsck --full --strict; clean checkout"}
        (delivery/"REFS.json").write_text(canonical(proof),encoding="utf-8")
        graph=git(mirror,"log","--branches","--tags","--graph","--decorate=short","--oneline","--color=never")
        # Let readers see the measured outcome and its commit graph without installing Git.
        summary = result_bytes.rstrip() + b"\n\n" if result_file.endswith(".md") else b""
        (delivery/"EVOLUTION.txt").write_bytes(summary + graph)
        (delivery/"RESTORE.md").write_text(
            "# Restore the research history\n\nRun in the extracted folder.\n\n"
            "    sha256sum -c SHA256SUMS\n"
            "    git clone --mirror ./wiki-goal.bundle wiki-goal.git\n"
            "    git -C wiki-goal.git fsck --full --strict\n"
            "    git clone ./wiki-goal.bundle wiki-goal\n"
            "    git -C wiki-goal log --all --graph --oneline --decorate\n\n"
            "The mirror restores all original refs/heads and refs/tags. A normal clone checks out the "
            "active branch and represents other branches as remote tracking refs. REFS.json pins the "
            "result commit and artifact. The bundle contains committed source and selected aggregate "
            "evidence. Historical live model runs depend on their authorized external model, CLI, "
            "and private receipt ledger. See HISTORY.md and research/EVOLUTION-PACKAGE.md in the checkout.\n",
            encoding="utf-8")
        checks="".join(sha((delivery/name).read_bytes())+"  "+name+"\n" for name in MEMBERS[:-1])
        (delivery/"SHA256SUMS").write_text(checks,encoding="ascii")
        zip_path=delivery/"wiki-goal-evolution.zip"
        with zipfile.ZipFile(zip_path,"w",zipfile.ZIP_DEFLATED) as z:
            for name in MEMBERS:
                z.write(delivery/name,name)
        with zipfile.ZipFile(zip_path) as z:
            if tuple(z.namelist())!=MEMBERS or z.testzip() or any(
                    z.read(name)!=(delivery/name).read_bytes() for name in MEMBERS):
                raise ValueError("ZIP validation failed")
        if out.exists():
            raise ValueError("Output directory appeared during packaging")
        os.rename(delivery,out)
    return {"zip":str(out/"wiki-goal-evolution.zip"),"sha256":sha((out/"wiki-goal-evolution.zip").read_bytes()),
            "branches":sum(name.startswith("refs/heads/") for name in before),
            "tags":sum(name.startswith("refs/tags/") for name in before),"result_commit":selected}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,default=Path(__file__).resolve().parents[1])
    sub=parser.add_subparsers(dest="action",required=True)
    inv=sub.add_parser("inventory"); inv.add_argument("--out",required=True,type=Path)
    ship=sub.add_parser("pack")
    ship.add_argument("--allow",type=Path,required=True)
    ship.add_argument("--result-file",required=True,help="reviewed, committed aggregate result (repo-relative)")
    ship.add_argument("--result-ref",default="HEAD")
    ship.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    if args.action=="inventory":
        catalog,_=inventory(args.repo)
        with args.out.open("x",encoding="utf-8") as f:
            f.write(canonical(catalog))
        print(f"{len(catalog['entries'])} new path/hash pairs to review")
    else:
        print(canonical(pack(args.repo,args.allow,args.result_file,args.result_ref,args.out.resolve())),end="")


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError) as exc:
        raise SystemExit(str(exc))
