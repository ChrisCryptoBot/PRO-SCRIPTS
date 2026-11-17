"""Where things live.  Machine-specific paths come from local.settings.json (never committed).

Lookup order: $PRO_SCRIPTS_SETTINGS, then <app folder>/local.settings.json.  Anything missing
falls back to a layout relative to the app folder (app folder sits inside COURT REPORTING).
"""
import json
import os
import sys
from dataclasses import dataclass, field

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


@dataclass
class Settings:
    court_reporting_root: str
    pipeline_python: str
    jobs_root: str
    data_root: str
    delivery_dir: str
    reference_job: str = ""
    reference_expect: dict = field(default_factory=dict)
    index_db: str = ""
    # M-12 (override policy) is still an open decision for the owner, so a person may NOT deliver past an open
    # checklist item unless local.settings.json sets "allow_gate_overrides": true.
    allow_gate_overrides: bool = False

    @property
    def pipeline_dir(self):
        return os.path.join(self.court_reporting_root, "AI INGESTION SOFTWARE", "pipeline")

    @property
    def builder_dir(self):
        return os.path.join(self.court_reporting_root, "FORMAT INSTRUCTIONS", "UFM_HEARING_BUILDER")

    @property
    def crp(self):
        return os.path.join(self.pipeline_dir, "crp.py")

    @property
    def template_dir(self):
        return os.path.join(self.court_reporting_root, "FORMAT INSTRUCTIONS", "templates")


def load_settings(path=None):
    path = path or os.environ.get("PRO_SCRIPTS_SETTINGS") or os.path.join(APP_DIR, "local.settings.json")
    raw = {}
    if os.path.exists(path):
        raw = json.load(open(path, encoding="utf-8-sig"))
    cr = raw.get("court_reporting_root") or os.path.dirname(APP_DIR)
    home = os.path.expanduser("~")
    s = Settings(
        court_reporting_root=cr,
        pipeline_python=raw.get("pipeline_python")
        or os.path.join(home, ".court-pipeline", "venv", "Scripts", "python.exe"),
        jobs_root=raw.get("jobs_root") or os.path.join(cr, "_PRO_SCRIPTS_DEV", "jobs"),
        data_root=raw.get("data_root") or os.path.join(cr, "_PRO_SCRIPTS_DEV", "workspace"),
        delivery_dir=raw.get("delivery_dir") or os.path.join(cr, "_PRO_SCRIPTS_DEV", "delivered"),
        reference_job=raw.get("reference_job", ""),
        reference_expect=raw.get("reference_expect", {}),
        index_db=raw.get("index_db")
        or os.path.join(os.environ.get("LOCALAPPDATA", home), "ProScripts", "index.sqlite"),
        allow_gate_overrides=bool(raw.get("allow_gate_overrides", False)),
    )
    return s


class BuilderNotFoundError(RuntimeError):
    pass


class PipelineNotFoundError(RuntimeError):
    pass


_builder_on_path = False


def check_pipeline(settings):
    """Verify that crp.py and the pipeline python executable exist."""
    import logging
    logger = logging.getLogger("pro_scripts")
    if not os.path.exists(settings.crp):
        logger.error("Pipeline crp.py missing at: %s", settings.crp)
        raise PipelineNotFoundError("The pipeline script could not be found on this PC; check Settings.")
    if not os.path.exists(settings.pipeline_python):
        logger.error("Pipeline python missing at: %s", settings.pipeline_python)
        raise PipelineNotFoundError("The pipeline python executable could not be found on this PC; check Settings.")


def import_builder(settings):
    """Make the production builder importable (render(), checks) without copying it."""
    global _builder_on_path
    import logging
    logger = logging.getLogger("pro_scripts")
    if not os.path.isdir(settings.builder_dir) or not os.path.exists(os.path.join(settings.builder_dir, "build_volume.py")):
        logger.error("Transcript builder missing at: %s", settings.builder_dir)
        raise BuilderNotFoundError("The transcript builder could not be found on this PC; check Settings.")
    if not _builder_on_path:
        sys.path.insert(0, settings.builder_dir)
        _builder_on_path = True
    try:
        import build_volume  # noqa: F401
        return build_volume
    except Exception as exc:
        logger.error("Failed to load transcript builder from %s: %s", settings.builder_dir, exc, exc_info=True)
        raise BuilderNotFoundError("The transcript builder could not be found on this PC; check Settings.") from exc
