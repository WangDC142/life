"""Pending message delivery boundary.

The current pending-message implementation still lives inside
``src.yoshino_life.app.routes`` because it is tightly coupled to Flask request
handling and the in-memory app context. This module marks the intended home for
that logic as the project structure is refined.
"""

ACTIVE_IMAGE_JOB_STATUSES = {"submitted", "queued", "running"}
TERMINAL_IMAGE_JOB_STATUSES = {"ready", "failed", "success", "error"}
