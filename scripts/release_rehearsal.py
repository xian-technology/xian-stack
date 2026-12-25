"""Judge the runs that build and check a planned release before its tag exists."""


def newest(tag: str, runs: list[dict]) -> dict | None:
    """The latest rehearsal of a tag. GitHub lists the newest run first."""
    return next((run for run in runs if run["display_title"] == f"Rehearsal of {tag}"), None)


def problem(tag: str, run: dict | None) -> str | None:
    """Why this rehearsal does not allow the release yet."""
    if run is None:
        return f"{tag} has not been rehearsed"
    if run["status"] != "completed":
        return f"{tag} is still being rehearsed: {run['html_url']}"
    if run["conclusion"] != "success":
        return f"{tag} failed its rehearsal: {run['html_url']}"
    return None


def should_start(run: dict | None) -> bool:
    return run is None or (run["status"] == "completed" and run["conclusion"] != "success")
