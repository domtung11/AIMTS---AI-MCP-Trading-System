---
description: Generate AIMTS daily dashboard for all 32 watchlist symbols
agent: build
---

Read the prompt file at `./prompts/aimts_orchestrator_v6_opencode.md` and execute it in full.

When you reach Section 2 (Agent Spawning), use the `task` tool with `subagent_type: "general"` to launch 5 parallel sub-agents, one per batch. Each sub-agent receives the agent contract from Section 2, which itself references `aimts_dashboard_prompt_v4_opencode.md` Steps 1.5 and 2.

The MCP server provides all data-fetch tools. Call them by exact name as listed in the orchestrator's Appendix A.

The `render_dashboard` tool writes the final HTML to `.dashboards/`. Report tool errors verbatim — the server's error messages are diagnostic.
