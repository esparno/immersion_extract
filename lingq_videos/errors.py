"""Errors that are reported to the user as a message."""

from __future__ import annotations


class WorkflowError(Exception):
    """An expected failure, reported to the user as a message."""


class ProRequiredError(WorkflowError):
    """The settings need MacWhisper Pro. This stops the whole run."""
