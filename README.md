# claude-watchdog

A session quality enforcement system for [Claude Code](https://claude.ai/code). Tracks read:write tool call ratios per session, gates premature edits, scores sessions at completion, and keeps `effortLevel` pinned to `high`.

## Why

Claude Code's default behavior varies significantly by effort level. At `low`, it jumps to edits with minimal exploration (avg ratio 0.8:1). At `high`, it reads deeply before writing (avg ratio 6.3:1). The difference in session quality scores is 4.0 vs 8.5 out of 10 — across every task type tested.

This system enforces that discipline structurally:
- **Blocks** edits when read:write ratio falls below 3:1
- **Logs** every tool call to a local SQLite database
- **Scores** each session at completion
- **Pins** `effortLevel=high` at session start before Claude Code can reset it

## How it works

Four Claude Code hooks wired into `~/.claude/settings.json`:

| Hook | Event | What it does |
|------|-------|-------------|
| `enforce_effort.py` | SessionStart | Atomically sets `effortLevel=high` in settings.json if it was reset |
| `session_tracker.py` | PostToolUse | Logs Read/Glob/Grep/Write/Edit/MultiEdit to `watchdog.db` |
| `pre_tool_use.py` | PreToolUse | Blocks Write/Edit/MultiEdit if session ratio < 3:1 |
| `stop_auditor.py` | Stop | Scores session via Ollama (heuristic fallback), appends to `dashboard.jsonl` |

## Setup

### 1. Clone

```bash
git clone https://github.com/michaewahl/claude-watchdog.git
cd claude-watchdog
```

### 2. Wire hooks into `~/.claude/settings.json`

Add the following to the `hooks` section. Replace `/path/to/claude-watchdog` with your actual clone path.

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [{
          "type": "command",
          "command": "python3 /path/to/claude-watchdog/hooks/enforce_effort.py"
        }]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Read|Glob|Grep|Write|Edit|MultiEdit|Bash",
        "hooks": [{
          "type": "command",
          "command": "python3 /path/to/claude-watchdog/hooks/session_tracker.py"
        }]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [{
          "type": "command",
          "command": "python3 /path/to/claude-watchdog/hooks/pre_tool_use.py"
        }]
      }
    ],
    "Stop": [
      {
        "hooks": [{
          "type": "command",
          "command": "python3 /path/to/claude-watchdog/hooks/stop_auditor.py"
        }]
      }
    ]
  }
}
```

### 3. (Optional) Ollama for LLM-scored verdicts

The `stop_auditor` will call a local Ollama instance for session scoring. Without it, a heuristic score is used instead — no setup required.

```bash
ollama pull qwen2.5-coder:7b
```

## Usage

Once hooks are wired, everything runs automatically. After each session:

```bash
# View session scores
cat dashboard.jsonl | python3 -c "import json,sys; [print(json.dumps(e, indent=2)) for e in [json.loads(l) for l in sys.stdin] if l.strip()]"

# Full baseline report
python3 analyze_logs.py

# Generate charts (requires matplotlib)
pip install matplotlib scipy
python3 visualize.py
python3 visualize_extended.py
```

## Results

Tested across 39 engineering scenarios (auth refactors, DB migrations, security audits, Stripe webhooks, GraphQL migrations, k8s health checks, and more) with 60 sessions per effort level:

| Effort | Avg Ratio | Avg Score | % Clearing 3:1 |
|--------|-----------|-----------|----------------|
| `low` | 0.80:1 | 4.0 | 0% |
| `medium` | 2.55:1 | 6.0 | 18% |
| `high` | 6.30:1 | 8.5 | 100% |

Ratio is a strong predictor of score (r=0.97). The effect holds across all scenario types — no exceptions in the heatmap.

The intra-session decay chart shows the key behavioral difference: `high` effort maintains its ratio throughout the session; `low` and `medium` degrade over time.

## Files

```
hooks/
  enforce_effort.py     # SessionStart — pins effortLevel=high
  session_tracker.py    # PostToolUse — logs tool calls to watchdog.db
  pre_tool_use.py       # PreToolUse  — ratio gate + path-scope guard
  stop_auditor.py       # Stop        — scores session, writes dashboard.jsonl

analyze_logs.py         # CLI report: ratio baselines, pre/post comparison
visualize.py            # 4-panel overview chart
visualize_extended.py   # 6-panel deep dive + 4-panel consistency charts
generate_synthetic_data.py  # Generate test data across effort levels/scenarios
```

Runtime files (`watchdog.db`, `dashboard.jsonl`, `*.png`) are gitignored — generated locally by the hooks.

## Tuning

**Ratio threshold** — default 3:1. Change `RATIO_THRESHOLD` in `hooks/pre_tool_use.py`.

**Effort level** — default `high`. Change `TARGET_LEVEL` in `hooks/enforce_effort.py`.

**Ollama model** — default `qwen2.5-coder:7b`. Change `OLLAMA_MODEL` in `hooks/stop_auditor.py`.
