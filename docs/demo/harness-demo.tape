# VHS tape for docs/demo/harness-demo.gif: one example task, from a fresh
# clone of the template to the emitted session artifact.
#
# Re-render from the repository root after the CLIs change:
#   vhs docs/demo/harness-demo.tape
# Needs vhs (github.com/charmbracelet/vhs), ttyd, ffmpeg and jq on PATH.
#
# Every command shown runs for real against a throwaway clone in
# /tmp/my-task. ICON itself is not built or run: that needs a machine
# profile's toolchain, so the demo stops at `icon status` for that part.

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

Type "# 1. Turn the fresh clone into an instance of one task"
Enter
Sleep 500ms
Type "tools/bin/harness init && tools/bin/harness sync"
Enter
Sleep 2s

Type "# 2. Describe the task in solve.json (here: a prepared example)"
Enter
Sleep 500ms
Type "cp docs/demo/nproma-sweep.solve.json solve.json"
Enter
Sleep 500ms
Type `jq '{name, goal, "definition-of-done"}' solve.json`
Enter
Sleep 3s
Type "tools/bin/harness dod init"
Enter
Sleep 2s
Type "clear"
Enter

Type "# 3. Each agent session starts from the lab record"
Enter
Sleep 500ms
Type "tools/bin/harness session start | head -n 24"
Enter
Sleep 5s
Type "clear"
Enter

Type "# 4. The agent works through the icon CLI (build, run, verify)"
Enter
Sleep 500ms
Type "tools/bin/icon status"
Enter
Sleep 3s

Type "# Hard rules are enforced, not just written down"
Enter
Sleep 500ms
Type `echo '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"git push origin main"}}' | tools/bin/harness hook`
Enter
Sleep 3s
Type "clear"
Enter

Type "# 5. The task cannot be closed with unticked definition-of-done items"
Enter
Sleep 500ms
Type `tools/bin/harness session end --outcome "sweep done" --task-complete`
Enter
Sleep 3s

Type "# ...but a session can end and emit its artifact for review"
Enter
Sleep 500ms
Type `tools/bin/harness session end --outcome "planned the sweep" --emit-artifact`
Enter
Sleep 2s
Type "ls workspace/output/harness-artifacts/nproma-sweep/*/"
Enter
Sleep 5s
