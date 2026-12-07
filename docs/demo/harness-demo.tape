# VHS tape for docs/demo/harness-demo.gif: the way into the harness, from a
# fresh clone to the point where the agent session starts.
#
# Re-render from the repository root after the CLIs change:
#   vhs docs/demo/harness-demo.tape
# Needs vhs (github.com/charmbracelet/vhs), ttyd, ffmpeg and jq on PATH.
#
# Every command shown runs for real against a throwaway clone in
# /tmp/my-task. The agent itself is not started: the tape ends at the
# command that starts it, after showing what a session begins from and one
# call the guard refuses.

Output docs/demo/harness-demo.gif

Set Shell bash
Set FontSize 15
Set Width 1200
Set Height 700
Set Padding 20
Set TypingSpeed 35ms
Set Theme "Catppuccin Mocha"

# Setup, not recorded: a fresh clone of this checkout, including the
# uncommitted demo files, and a short prompt.
Hide
Type "export PS1='\[\e[1;36m\]my-task\[\e[0m\] $ ' && rm -rf /tmp/my-task && git clone -q . /tmp/my-task && mkdir -p /tmp/my-task/docs && cp -r docs/demo /tmp/my-task/docs/ && cd /tmp/my-task && clear"
Enter
Sleep 2s
Show

Type "# 1. A fresh clone becomes the instance of one task"
Enter
Sleep 500ms
Type "./agenticon init"
Enter
Sleep 2500ms

Type "# 2. Describe the task in solve.json (here: a prepared example)"
Enter
Sleep 500ms
Type "cp docs/demo/nproma-sweep.solve.json solve.json"
Enter
Sleep 500ms
Type `jq '{goal, "definition-of-done", "allowed-scope"}' solve.json`
Enter
Sleep 5s
Type "clear"
Enter

Type "# A session begins from the task and the lab record, not from memory"
Enter
Sleep 500ms
Type "./agenticon session start | head -n 12"
Enter
Sleep 5s

Type "# and the rules are enforced: this is what the agent gets for a push"
Enter
Sleep 500ms
Type `echo '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"git push origin main"}}' | ./agenticon hook`
Enter
Sleep 5s
Type "clear"
Enter

Type "# 3. Start the agent in this shell and tell it to begin"
Enter
Sleep 500ms
Type "claude   # or: opencode"
Sleep 4s
