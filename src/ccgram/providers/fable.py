"""Fable provider: the user's real-API Claude Code wrapper variant (fork-only).

fable is a wrapper script (``~/.local/bin/fable``) that points
``CLAUDE_CONFIG_DIR`` at the fable mirrored config dir and execs the
Claude CLI: same TUI, same transcript schema, same hooks. Same shape
as the zai variant, different config root and provider identity.

Selected from the /new provider picker when a fable session should run
beside zai or official-claude ones. Sessions launched this way are
still *tracked* as claude (hooks/transcripts are claude-format); the
variant matters at launch and relaunch time, and for the topic label
via the transcript marker.
"""

from dataclasses import replace

from .claude import ClaudeProvider


class FableProvider(ClaudeProvider):
    """Claude Code via the fable wrapper (mirrored config dir)."""

    _CAPS = replace(
        ClaudeProvider._CAPS,
        name="fable",
        launch_command="fable",
    )
