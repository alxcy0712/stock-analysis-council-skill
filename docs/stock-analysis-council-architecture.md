# Stock Analysis Council Architecture

![Stock Analysis Council architecture](./stock-analysis-council-architecture.svg)

This diagram tracks the production workflow implemented by the skill:

1. Hosted or local entrypoints call `CouncilOrchestrator`.
2. The structured collector builds and freezes the fact packet before any seat runs.
3. Asset and sector routing compile the active template from `config/templates.json`.
4. The fixed 12-seat council receives the same frozen fact packet and active template.
5. The native release gate decides `formal`, `draft`, or `blocked`, then renders local Markdown or Feishu-compatible output.

