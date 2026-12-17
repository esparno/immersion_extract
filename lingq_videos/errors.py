"""Errors that are reported to the user as a message."""

from __future__ import annotations


class WorkflowError(Exception):
    """An expected failure, reported to the user as a message."""


class SkipEpisode(WorkflowError):
    """An episode that is left out on purpose, for the reason in the message. Not a failure."""


class ProRequiredError(WorkflowError):
    """The settings need MacWhisper Pro. This stops the whole run."""
