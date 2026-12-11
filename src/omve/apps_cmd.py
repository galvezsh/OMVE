"""`omve apps`: list, up, down, restart, logs, update of the profile's apps (compose in the app
folder; down keeps the data; update = SpyTower's omve-update --project)."""

from omve.engine.runner import EXIT_ERROR, EXIT_OK, EXIT_USAGE
from omve.errors import E_PROFILE_VALUE, OmveError
from omve.profile import model
from omve.system import Sys
from omve.ui import Ui

ACTIONS = ("list", "up", "down", "restart", "logs", "update")


def rows(profile: model.Profile, sys: Sys) -> list[tuple[str, ...]]:
    """(project, service, state, health, image, update) for every app of the profile and leftovers."""
    names = sorted({a.name for a in profile.apps} | set(sys.docker.projects()))
    out = []
    for name in names:
        cs = sys.docker.project_containers(name)
        mark = "" if any(a.name == name for a in profile.apps) else " (not in the profile)"
        if not cs:
            out.append((name + mark, "-", "not deployed", "", "", ""))
        for c in sorted(cs, key=lambda c: c["service"]):
            out.append(
                (
                    name + mark,
                    c["service"],
                    c["state"],
                    c["health"] or "-",
                    c["image"],
                    c.get("update") or "-",
                )
            )
    return out


def table(ui: Ui, data: list[tuple[str, ...]]) -> None:
    """Aligned columns."""
    head = ("APP", "SERVICE", "STATE", "HEALTH", "IMAGE", "UPDATE")
    widths = [max(len(r[i]) for r in [head, *data]) for i in range(len(head))]
    for r in [head, *data]:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip(), file=ui.out)


def run(profile: model.Profile, sys: Sys, ui: Ui, action: str, app: str | None, follow: bool) -> int:
    """One `omve apps` action; returns the exit code."""
    if action == "list":
        table(ui, rows(profile, sys))
        return EXIT_OK
    if not app:
        ui.fail(f"omve apps {action} needs an app name")
        return EXIT_USAGE
    known = {a.name: a for a in profile.apps}
    if app not in known and not (action == "down" and app in sys.docker.projects()):
        raise OmveError(E_PROFILE_VALUE, f"no app {app} in the profile", "apps: " + ", ".join(sorted(known)))
    d = f"{profile.storage.fast.mountpoint}/apps/{app}" if app in known else None
    if action == "update":
        rc = sys.docker.update_project(app)
    else:
        args = {
            "up": ("up", "-d", "--wait", "--wait-timeout", "600"),
            "down": ("down",),
            "restart": ("restart",),
            "logs": ("logs", "--tail", "200", *(("-f",) if follow else ())),
        }[action]
        rc = sys.docker.compose_attached(app, d, *args)
    if rc not in (0, 130):
        ui.fail(f"omve apps {action} {app}: exit code {rc}")
        return EXIT_ERROR
    if action in ("up", "down", "restart"):
        ui.done(f"{app}: {action}")
    return EXIT_OK
