"""Copy the EPYC launcher and its Python runtime into a benchmark capsule."""

from pathlib import Path
from shutil import copy2, copytree, ignore_patterns


def stage_runtime(repository: Path, destination: Path) -> None:
    scripts = destination / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    copy2(repository / "scripts" / "__init__.py", scripts)
    copytree(repository / "scripts" / "claasp_bench", scripts / "claasp_bench",
             ignore=ignore_patterns("__pycache__"))
    copytree(repository / "schemas", destination / "schemas",
             ignore=ignore_patterns("__pycache__"))
    copy2(repository / "scripts" / "run-epyc-campaign.sh", destination)
