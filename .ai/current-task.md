# Current task

Enable and diagnose presenter voice commands.

- Writer: Codex.
- Review: Claude Code was not available in this environment; no separate reviewer.
- Voice is enabled by default; `launch.bat` installs the optional microphone dependencies
  once for existing environments and includes them on new installs.
- Startup failures now report microphone permission, device, and dependency checks in the
  Vector log. README explains voice setup and disabling the feature.
- Verification: `git diff --check` passed. Tests and live microphone use were not run.
- Existing requested full-screen swipe navigation remains implemented in
  `vector/intent/intent.py`.
