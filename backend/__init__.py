"""Backend package configuration and project resource paths."""

from pathlib import Path


# The package lives directly below the repository root in both local and Docker runs.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
