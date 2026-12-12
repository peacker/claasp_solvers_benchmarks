"""Named solver configurations and exact native Gurobi option forwarding."""

from dataclasses import dataclass, field
import re

# These strategy options keep the solver's goal, tolerances and resource limits fixed.
GUROBI_STRATEGY_OPTIONS = {
    "MIPFocus": (0, 3), "Presolve": (-1, 2), "Cuts": (-1, 3),
    "Symmetry": (-1, 2), "VarBranch": (-1, 3), "Method": (-1, 5),
    "NodeMethod": (-1, 3), "Heuristics": (0, 1),
}


@dataclass(frozen=True)
class SolverConfig:
    name: str | None = None
    options: dict = field(default_factory=dict)


def parse_solver_configurations(raw, engines):
    if not isinstance(raw, dict):
        raise ValueError("solver_configurations must map engines to lists of named options")
    configurations = {}
    for engine, entries in raw.items():
        if engine != "gurobi" or engine not in engines:
            raise ValueError(f"configurations are not supported for engine {engine!r}")
        if not isinstance(entries, list) or not entries:
            raise ValueError("each configured engine requires a nonempty list")
        names, parsed = set(), []
        for item in entries:
            if not isinstance(item, dict) or set(item) - {"name", "options"}:
                raise ValueError("expected a configuration name and options object")
            name, options = item.get("name"), item.get("options", {})
            if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name) or name in names:
                raise ValueError(f"invalid or duplicate configuration name {name!r}")
            if not isinstance(options, dict):
                raise ValueError("Gurobi options must be a mapping of parameter names to numbers")
            for key, value in options.items():
                bounds = GUROBI_STRATEGY_OPTIONS.get(key)
                kinds = (int, float) if key == "Heuristics" else (int,)
                if not bounds or type(value) not in kinds or not bounds[0] <= value <= bounds[1]:
                    raise ValueError(f"unsupported Gurobi strategy option or value {key}={value!r}")
            names.add(name)
            parsed.append(SolverConfig(name, dict(sorted(options.items()))))
        configurations[engine] = tuple(parsed)
    return configurations


def native_gurobi(source, folder, model, args, configuration):
    """Forward strategy options while retaining the staged native runner and its verifier.

    The native runner imports its command builder from its own module. This
    scoped override applies only to this serial call and always restores it.
    """
    import native_smoke

    original = native_smoke.command

    def configured_command(engine, model_path, output, run_args):
        command = original(engine, model_path, output, run_args)
        changed = [f"{key}={value}" for key, value in configuration.options.items()]
        return [*command[:-1], *changed, command[-1]]

    native_smoke.command = configured_command
    try:
        return native_smoke.run("gurobi", source, folder, model, args)
    finally:
        native_smoke.command = original
