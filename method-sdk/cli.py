"""Create R method drafts and run examples and tests on synthetic inputs only."""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

# lab.sh uses python -I. Import only from the operator-controlled SDK directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox import DRAFTS, IMAGE, SDK, TEMPLATES, build, command, ensure_image, package, snapshot
from audit import qualification


def method_id(value):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", value):
        raise argparse.ArgumentTypeError("use a lowercase method ID, e.g. spearman")
    return value


def create(folder, name, template):
    source = TEMPLATES / template
    folder.parent.mkdir(exist_ok=True)
    folder.mkdir()  # never merge with an existing draft
    manifest = (source / "manifest.yaml").read_text()
    (folder / "manifest.yaml").write_text(f"id: {name}\n" + manifest)
    shutil.copyfile(source / "method.R", folder / "method.R")
    shutil.copyfile(SDK / "example.R", folder / "example.R")
    (folder / "tests").mkdir()
    shutil.copyfile(source / "test.R", folder / "tests" / "test.R")
    print(f"Created {folder} from {template}. Next: lab.sh method dev {name}")


def main():
    parser = argparse.ArgumentParser(prog="lab.sh method", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    templates = sorted(p.name for p in TEMPLATES.iterdir() if p.is_dir())
    new = commands.add_parser("new", help="create a draft from a working example")
    new.add_argument("name", type=method_id)
    new.add_argument("--from", dest="template", choices=templates,
                     help="default: matching template, otherwise spearman")
    commands.add_parser("build", help="prepare the development image (automatic on first use)")
    for action, help_text in [("dev", "run example.R"), ("test", "check the contract and run tests/*.R")]:
        commands.add_parser(action, help=help_text).add_argument("name", type=method_id)
    for action, help_text in [("qualify", "run offline statistical qualification"),
                              ("audit", "qualify and request two independent AI reviews")]:
        sub = commands.add_parser(action, help=help_text)
        sub.add_argument("name", type=method_id)
        sub.add_argument("--profile", choices=templates, help="statistical profile (default: method ID)")
        if action == "audit":
            qualification.add_review_arguments(sub)
    args = parser.parse_args()
    if args.action == "build":
        return build()
    if DRAFTS.is_symlink():
        raise ValueError(f"{DRAFTS} must not be a symlink")
    folder = DRAFTS / args.name
    if args.action == "new":
        template = args.template or (args.name if args.name in templates else "spearman")
        return create(folder, args.name, template)
    if args.action in ("qualify", "audit"):
        return qualification.run(args, folder)
    archive = package(snapshot(folder, args.action))
    ensure_image()
    print(f"Draft {args.name} | synthetic data only | no approval issued", flush=True)
    subprocess.run(command(IMAGE, "sdk.R", args.action, args.name), input=archive, check=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (ValueError, OSError) as exc:
        sys.exit(f"lab method: {exc}")
