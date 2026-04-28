# Runtime Contract

## Default entry

For stock, ETF, index, and futures requests, start with the local runner:

```bash
python scripts/run_council.py "贵州茅台" --summary-only --pretty
python scripts/run_council.py "腾讯控股" --report-format feishu_doc --pretty
python scripts/run_council.py "600519.SH" --stream-progress --summary-only
```

The runner executes the Python orchestrator with the bundled structured collector first. Generic web search belongs after collector gaps remain.

## Hosted integration

Use `CouncilOrchestrator(...)` directly when the host can call Python.

Recommended wiring:

- `data_collector=AkshareCollector()`
- `progress_callback=ChatProgressBridge(sender=...)`
- `subagent_runner=...` when an external model should write seat output
- `harness_synthesizer=...` when an external harness should tag or observe synthesis

## Target resolution

`AkshareCollector.resolve_target()` accepts:

- canonical symbols such as `600519.SH`, `000001.SZ`, `0700.HK`
- raw codes when unambiguous
- company/security names such as `贵州茅台`, `平安银行`, `腾讯控股`

The resolver uses bundled public stock lists from CNInfo. This keeps name-to-symbol resolution inside the local structured route.

## Seat harness contract

When `subagent_runner` is provided, the orchestrator passes `seat_task` plus the legacy kwargs. `seat_task` is the preferred interface.

`seat_task` includes:

- protocol version
- target identity
- `master_id`
- `report_mode_hint`
- `master_prompt`
- active template summary
- template assessment
- frozen fact packet with verified facts and capped evidence rows
- `runner_policy`
- `runner_instructions`
- explicit output contract

Runner guidance:

1. Read only `seat_task`.
2. Disable tool use for seat execution. OpenClaw seat runs should execute with network, browser, and search tools turned off.
3. Use `seat_task["runner_policy"]` as the host-side execution policy.
4. Use `seat_task["runner_instructions"]` as the preferred prompt wrapper.
5. Return a JSON object or `seat_json` + `seat_narrative`.
6. Cite only `verified_claim_ids` found in the task.
7. Let the orchestrator validate fields, lengths, and numeric grounding.

Recommended OpenClaw host behavior:

- pass only `seat_task` into the seat model prompt
- omit legacy kwargs from the prompt body
- omit tool schemas for seat runs
- keep seats inside the frozen fact packet
- express missing data through draft-safe fields instead of tool calls

Minimal runner shape:

```python
async def runner(master_id: str, seat_task: dict, **_: object) -> dict:
    response = await llm_client.generate_json(
        system=seat_task["runner_instructions"]["system_prompt"],
        prompt=seat_task["runner_instructions"]["user_prompt"],
        task=seat_task,
        tools=[],
    )
    return response
```

## Validation loop

Use a plan-validate-execute loop for external models:

1. Build `seat_task`
2. Ask the model for structured output
3. Call `CouncilOrchestrator.validate_seat_output(...)`
4. Retry or downgrade on validation failure

The same principle applies to report-level evaluation: inspect traces, compare runs, and grade regressions before expanding the skill.

## Synthesis harness contract

`harness_synthesizer` receives `synthesis_task`.

`synthesis_task` includes:

- target identity
- active template summary
- fact packet summary
- validated seat outputs

Current usage:

- tagging the synthesis engine
- harness-side observability
- structured grading and trace collection

Release gating remains inside the native orchestrator.
