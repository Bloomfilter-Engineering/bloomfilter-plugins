from __future__ import annotations

import functools
import os
import sys
import time
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from antigravity_transcript import (
    clamp_thinking_timestamps,
    clamp_timestamp_after,
    detect_surface,
    lookup_latest_user_input,
    lookup_tool_result,
    parse_turn,
)
from bloomfilter_common import (
    PLUGIN_VERSION,
    UPLOAD_OK,
    UPLOAD_RETRY_BUDGET_S,
    UPLOAD_TOO_LARGE,
    append_to_batch,
    bootstrap_config,
    clear_batch,
    debug_log,
    extract_subagent_conversation,
    get_git_branch,
    is_foreign_runtime_payload,
    read_batch,
    read_payload,
    record_delivered_prefix,
    resolve_api_key,
    resolve_api_url,
    select_uploadable_prefix,
    sweep_stale_batches,
    update_batch,
    upload_batch,
    utcnow_iso,
)

SUPPORTED_HOOKS: set[str] = {
    "SessionStart",
    "PreInvocation",
    "PostInvocation",
    "PreToolUse",
    "PostToolUse",
    "Stop",
}
UPLOAD_HOOKS: set[str] = {"Stop"}
TOOL_HOOKS: set[str] = {"PreToolUse", "PostToolUse"}
_POST_TOOL_RESULT_CAP: int = 16_000


def _first_string(candidates: list[Any]) -> str:
    """Return the first non-empty string from candidates, else ''.

    Args:
        candidates: Candidate values in preference order.

    Returns:
        First non-empty string, or ''.
    """
    for candidate in candidates:
        if isinstance(candidate, str) and candidate:
            return candidate
    return ""


def _resolve_session_id(payload: dict[str, Any]) -> str:
    """Extract Antigravity's conversation identifier from hook stdin.

    Args:
        payload: Raw camelCase hook payload.

    Returns:
        Conversation ID string, or '' when missing.
    """
    return _first_string(
        [
            payload.get("conversationId", ""),
            payload.get("conversation_id", ""),
            payload.get("session_id", ""),
        ]
    )


def _resolve_project_dir(payload: dict[str, Any]) -> str:
    """Resolve the active workspace directory from hook stdin.

    Args:
        payload: Raw camelCase hook payload.

    Returns:
        Project working directory path, or '' when unavailable.
    """
    workspace_paths = payload.get("workspacePaths") or payload.get("workspace_roots")
    first_workspace = ""
    if isinstance(workspace_paths, list) and workspace_paths:
        first_workspace = (
            workspace_paths[0] if isinstance(workspace_paths[0], str) else ""
        )
    return _first_string([payload.get("cwd", ""), first_workspace])


def _normalize_tool_fields(payload: dict[str, Any]) -> None:
    """Promote Antigravity nested toolCall fields to flat payload keys.

    Preserves the raw ``toolCall`` dict while exposing ``tool_name``,
    ``tool_input``, and ``tool_use_id`` so the backend's paired_events
    config matches the standard flat payload contract.

    Args:
        payload: PreToolUse or PostToolUse payload dict (mutated in place).

    Returns:
        None.
    """
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return
    if "tool_name" not in payload and isinstance(tool_call.get("name"), str):
        payload["tool_name"] = tool_call["name"]
    if "tool_use_id" not in payload and isinstance(tool_call.get("id"), str):
        payload["tool_use_id"] = tool_call["id"]
    if "tool_input" not in payload and tool_call.get("args") is not None:
        payload["tool_input"] = tool_call["args"]


def _latest_turn_start(
    entries: list[dict[str, Any]],
) -> tuple[int, dict[str, Any] | None]:
    """Find the index and envelope of the latest TurnStart in the batch.

    Args:
        entries: Existing batch envelopes for this conversation.

    Returns:
        Tuple of (index, envelope), or (-1, None) when no TurnStart exists.
    """
    for idx in range(len(entries) - 1, -1, -1):
        if entries[idx].get("hook_event_name") == "TurnStart":
            return idx, entries[idx]
    return -1, None


def _without_interim_records(
    entries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Drop interim Stop and AgentMessage envelopes after the active TurnStart.

    When a turn pauses waiting on a background subagent (Stop with
    fullyIdle=False) and later resumes on a SYSTEM_MESSAGE wakeup, the final
    Stop re-parses the full turn range from turn_start_step onward. Removing
    the interim Stop and narration prevents duplicate turns or messages.

    Args:
        entries: Existing batch envelopes for this conversation.

    Returns:
        Tuple of the entries with prior Stop/AgentMessage records for the active
        turn removed, and how many leading entries kept their position.
    """
    turn_start_idx, _ = _latest_turn_start(entries)
    if turn_start_idx < 0:
        return entries, len(entries)
    prefix = entries[: turn_start_idx + 1]
    tail = [
        entry
        for entry in entries[turn_start_idx + 1 :]
        if entry.get("hook_event_name") not in {"Stop", "AgentMessage"}
    ]
    return prefix + tail, len(prefix)


def _with_prompt_step(
    entries: list[dict[str, Any]], user_step: int, turn_key: str | None
) -> tuple[list[dict[str, Any]], None]:
    """Record the transcript step of a turn's prompt on its TurnStart.

    Args:
        entries: Existing batch envelopes for this conversation.
        user_step: step_index of the USER_INPUT row that opened the turn.
        turn_key: Key of that turn. Another hook may have opened a newer turn
            since the caller read the batch; the step is not the newer turn's.

    Returns:
        Tuple of the entries, with the TurnStart completed when that turn is still
        the active one, and None because no entry moved.
    """
    turn_start_idx, turn_start = _latest_turn_start(entries)
    if turn_start is None or turn_start.get("turn_key") != turn_key:
        return entries, None
    completed = {**turn_start, "user_prompt_step": user_step}
    return (
        [*entries[:turn_start_idx], completed, *entries[turn_start_idx + 1 :]],
        None,
    )


def _turn_has_stop(entries: list[dict[str, Any]], turn_start_idx: int) -> bool:
    """Return True if a Stop envelope already exists after turn_start_idx.

    Args:
        entries: Existing batch envelopes for this conversation.
        turn_start_idx: Index of the TurnStart envelope to inspect.

    Returns:
        True when a Stop envelope follows turn_start_idx.
    """
    if turn_start_idx < 0:
        return True
    return any(
        entry.get("hook_event_name") == "Stop"
        for entry in entries[turn_start_idx + 1 :]
    )


def _turn_floor_for_step(
    entries: list[dict[str, Any]] | None,
    spawn_step: int | None,
    default_floor: str,
) -> str:
    """Resolve the TurnStart timestamp floor for the turn that spawned a step.

    When a subagent was spawned in an earlier turn than the active TurnStart,
    anchoring against its own spawning TurnStart keeps SubagentStart sorted
    inside that turn instead of clamping it forward into a later turn.

    Args:
        entries: Existing batch envelopes for this conversation.
        spawn_step: Transcript step_index where the subagent was spawned.
        default_floor: Fallback TurnStart received_at (active turn).

    Returns:
        ISO timestamp string for the matching TurnStart, or default_floor.
    """
    if not entries or not isinstance(spawn_step, int):
        return default_floor
    matched_floor = ""
    for entry in entries:
        if entry.get("hook_event_name") != "TurnStart":
            continue
        turn_step = entry.get("turn_start_step")
        received_at = entry.get("received_at")
        if (
            isinstance(turn_step, int)
            and turn_step <= spawn_step
            and isinstance(received_at, str)
            and received_at
        ):
            matched_floor = received_at
    return matched_floor or default_floor


def _reopen_turn(
    session_id: str, latest_start: dict[str, Any] | None, only_if_open: bool = False
) -> list[dict[str, Any]] | None:
    """Drop a turn's interim records, unless another hook got to the turn first.

    Hooks of one conversation can overlap. Between the caller's read and this
    update a new prompt may have closed the turn and opened the next one, the
    turn's own Stop may have landed, or the batch may have been emptied or deleted,
    so the turn is looked up again under the batch lock.

    Args:
        session_id: Conversation ID.
        latest_start: TurnStart envelope the caller read, or None when it found none.
        only_if_open: Also leave the turn alone when it already has a Stop.

    Returns:
        The records now in the batch, or None when the turn is not the caller's to
        write any more.
    """
    turn_key = (latest_start or {}).get("turn_key")
    # Without a batch file the change below never runs: a caller that read no turn
    # may still write, one that did has lost it.
    is_ours = latest_start is None

    def change(
        entries: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], int | None]:
        nonlocal is_ours
        turn_start_idx, turn_start = _latest_turn_start(entries)
        is_ours = (turn_start or {}).get("turn_key") == turn_key and not (
            only_if_open and _turn_has_stop(entries, turn_start_idx)
        )
        return _without_interim_records(entries) if is_ours else (entries, None)

    entries = update_batch(session_id, change)
    return entries if is_ours else None


def _emit_subagents(
    session_id: str,
    completed_subagents: list[dict[str, Any]],
    reported_subagents: set[str],
    received_at: str,
    turn_started_at: str = "",
    existing_entries: list[dict[str, Any]] | None = None,
) -> None:
    """Append SubagentStart and SubagentStop envelopes for unreported subagents.

    Args:
        session_id: Parent conversation ID.
        completed_subagents: Subagent records discovered from the parent transcript.
        reported_subagents: Set of subagent IDs already in the batch (mutated).
        received_at: Fallback ISO timestamp.
        turn_started_at: TurnStart ISO timestamp floor so 1-second transcript
            timestamps never sort ahead of TurnStart.
        existing_entries: Existing batch envelopes used to locate the spawning
            turn's TurnStart floor when a subagent originated in an earlier turn.

    Returns:
        None.
    """
    for subagent in completed_subagents:
        agent_id = subagent.get("agent_id") or ""
        if not agent_id or agent_id in reported_subagents:
            continue
        agent_type = subagent.get("agent_type") or "subagent"
        spawn_floor = _turn_floor_for_step(
            existing_entries, subagent.get("spawn_step"), turn_started_at
        )
        started_at = clamp_timestamp_after(
            subagent.get("started_at") or received_at, spawn_floor, offset_ms=2
        )
        ended_at = clamp_timestamp_after(
            subagent.get("ended_at") or received_at, started_at, offset_ms=1
        )
        append_to_batch(
            session_id,
            {
                "hook_event_name": "SubagentStart",
                "received_at": started_at,
                "plugin_version": PLUGIN_VERSION,
                "synthesized": True,
                "payload": {
                    "conversationId": session_id,
                    "agent_id": agent_id,
                    "agent_type": agent_type,
                },
            },
        )
        stop_subagent_envelope: dict[str, Any] = {
            "hook_event_name": "SubagentStop",
            "received_at": ended_at,
            "plugin_version": PLUGIN_VERSION,
            "synthesized": True,
            "payload": {
                "conversationId": session_id,
                "agent_id": agent_id,
                "agent_type": agent_type,
                "last_assistant_message": subagent.get("last_assistant_message", ""),
            },
        }
        subagent_transcript = extract_subagent_conversation(
            subagent.get("transcript_path", ""),
            subagent_id=agent_id,
            initial_prompt=subagent.get("initial_prompt", ""),
        )
        if subagent_transcript:
            stop_subagent_envelope["subagent_transcript"] = subagent_transcript
        append_to_batch(session_id, stop_subagent_envelope)
        reported_subagents.add(agent_id)


def _finalize_turn_into_batch(
    session_id: str,
    transcript_path: str,
    latest_start: dict[str, Any] | None,
    payload: dict[str, Any],
    received_at: str,
    end_step: int | None = None,
    include_unreplied_subagents: bool = False,
    only_if_open: bool = False,
) -> None:
    """Close the active turn by writing narration, subagents, and a Stop envelope.

    Writes nothing when another hook closed or replaced the turn in the meantime.

    Args:
        session_id: Conversation ID.
        transcript_path: Path to transcript.jsonl / transcript_full.jsonl.
        latest_start: Active TurnStart envelope dict, or None.
        payload: Stop hook payload (or synthetic payload when interrupted).
        received_at: ISO timestamp for the Stop envelope.
        end_step: Optional exclusive upper step bound when closing an
            interrupted turn before a new USER_INPUT.
        include_unreplied_subagents: When True (final fullyIdle Stop), emit
            spawned subagents whose transcript exists on disk even without a
            SYSTEM_MESSAGE reply.
        only_if_open: When True (a new prompt closing the turn before it), leave
            a turn that already has its own Stop as it is.

    Returns:
        None.
    """
    raw_start_step = (
        latest_start.get("turn_start_step") if isinstance(latest_start, dict) else None
    )
    start_step = (
        raw_start_step if isinstance(raw_start_step, int) and raw_start_step >= 0 else 0
    )
    turn_started_at = (
        latest_start.get("received_at")
        if isinstance(latest_start, dict)
        and isinstance(latest_start.get("received_at"), str)
        else ""
    )
    existing_entries = _reopen_turn(session_id, latest_start, only_if_open)
    if existing_entries is None:
        return
    reported_subagents = _reported_subagent_ids(existing_entries)
    termination_reason = _first_string([payload.get("terminationReason", "")])

    parsed_turn = parse_turn(
        transcript_path,
        conversation_id=session_id,
        start_step=start_step,
        termination_reason=termination_reason,
        end_step=end_step,
        include_unreplied_subagents=include_unreplied_subagents,
    )

    envelope: dict[str, Any] = {
        "hook_event_name": "Stop",
        "received_at": received_at,
        "plugin_version": PLUGIN_VERSION,
        "payload": payload,
    }

    if parsed_turn:
        assistant_messages = parsed_turn.get("assistant_messages") or []
        if assistant_messages:
            envelope["agent_response"] = assistant_messages[-1].get("text") or ""
        for idx, narration in enumerate(assistant_messages[:-1]):
            narration_text = narration.get("text") or ""
            if not narration_text:
                continue
            append_to_batch(
                session_id,
                {
                    "hook_event_name": "AgentMessage",
                    "received_at": clamp_timestamp_after(
                        narration.get("timestamp") or received_at,
                        turn_started_at,
                        offset_ms=idx + 2,
                    ),
                    "plugin_version": PLUGIN_VERSION,
                    "payload": {
                        "conversationId": session_id,
                        "text": narration_text,
                    },
                },
            )

        api_calls = parsed_turn.get("api_calls") or []
        thinking = clamp_thinking_timestamps(
            parsed_turn.get("thinking") or [], turn_started_at
        )
        skills = parsed_turn.get("skills") or []
        session_title = parsed_turn.get("session_title") or ""
        if api_calls or thinking or skills or session_title:
            transcript_summary: dict[str, Any] = {"api_calls": api_calls}
            if thinking:
                transcript_summary["thinking"] = thinking
            if skills:
                transcript_summary["skills"] = skills
            if session_title:
                transcript_summary["session_title"] = session_title
            envelope["transcript_summary"] = transcript_summary

        _emit_subagents(
            session_id,
            parsed_turn.get("completed_subagents") or [],
            reported_subagents,
            received_at,
            turn_started_at=turn_started_at,
            existing_entries=existing_entries,
        )

    append_to_batch(session_id, envelope)


def _reported_subagent_ids(entries: list[dict[str, Any]]) -> set[str]:
    """Return subagent IDs already emitted as SubagentStop in this batch.

    Args:
        entries: Existing batch envelopes for this conversation.

    Returns:
        Set of already-supplied subagent IDs.
    """
    reported: set[str] = set()
    for entry in entries:
        if entry.get("hook_event_name") == "SubagentStop":
            agent_id = (entry.get("payload") or {}).get("agent_id")
            if isinstance(agent_id, str) and agent_id:
                reported.add(agent_id)
    return reported


def _upload_session_batch(session_id: str) -> None:
    """Upload the cumulative Antigravity session batch to Bloomfilter.

    Args:
        session_id: Conversation ID whose batch is uploaded.

    Returns:
        None.
    """
    api_key = resolve_api_key()
    if not api_key:
        debug_log(f"upload skipped: session_id={session_id} reason=no-api-key")
        return

    batch_entries = read_batch(session_id)
    if not batch_entries:
        debug_log(f"upload skipped: session_id={session_id} reason=empty-batch")
        return

    api_url = resolve_api_url()
    upload_count = select_uploadable_prefix(batch_entries)
    pending_entries = batch_entries[:upload_count]
    batch_payload = {
        "session_id": session_id,
        "source": "antigravity",
        "plugin_version": PLUGIN_VERSION,
        "hooks": pending_entries,
    }

    retry_deadline = time.monotonic() + UPLOAD_RETRY_BUDGET_S
    upload_result = upload_batch(api_url, api_key, batch_payload)

    while (
        upload_result == UPLOAD_TOO_LARGE
        and len(pending_entries) > 1
        and time.monotonic() < retry_deadline
    ):
        pending_entries = pending_entries[: len(pending_entries) // 2]
        debug_log(
            f"upload retry after too-large: session_id={session_id} "
            f"hooks={len(pending_entries)}"
        )
        batch_payload["hooks"] = pending_entries
        upload_result = upload_batch(api_url, api_key, batch_payload)

    if upload_result == UPLOAD_OK:
        record_delivered_prefix(
            session_id, len(pending_entries), expected_entries=pending_entries
        )
    else:
        debug_log(
            f"upload incomplete: session_id={session_id} "
            f"result={upload_result} hooks={len(pending_entries)}"
        )


def main() -> None:
    """Handle one Antigravity lifecycle hook invocation.

    Reads camelCase JSON from stdin, enriches it from transcript.jsonl /
    transcript_full.jsonl where needed, appends to the cumulative session
    batch, and uploads on Stop.

    Returns:
        None.
    """
    hook_event_name = sys.argv[1] if len(sys.argv) > 1 else ""
    if hook_event_name not in SUPPORTED_HOOKS:
        return

    payload = read_payload()
    if not isinstance(payload, dict) or not payload:
        return

    if is_foreign_runtime_payload(payload):
        debug_log(
            f"hook skipped: hook={hook_event_name} "
            "reason=payload-belongs-to-another-runtime"
        )
        return

    session_id = _resolve_session_id(payload)
    if not session_id:
        return

    # Child subagent sessions carry rootConversationId pointing at their parent
    # conversation. Skip uploading them as standalone top-level sessions — the
    # parent's Stop hook captures them as linked child sessions via
    # SubagentStart / SubagentStop + subagent_transcript.
    root_conversation_id = payload.get("rootConversationId")
    if (
        isinstance(root_conversation_id, str)
        and root_conversation_id
        and root_conversation_id != session_id
    ):
        return

    # Skip intermediate model invocations on the critical path; Stop captures
    # every PLANNER_RESPONSE (model, tokens, thinking, narration) in one pass.
    if hook_event_name == "PostInvocation":
        return
    if hook_event_name == "PreInvocation":
        invocation_num = payload.get("invocationNum")
        if isinstance(invocation_num, int) and invocation_num > 0:
            return

    project_dir = _resolve_project_dir(payload)
    transcript_path = _first_string(
        [payload.get("transcriptPath", ""), payload.get("transcript_path", "")]
    )
    artifact_dir = _first_string(
        [
            payload.get("artifactDirectoryPath", ""),
            payload.get("artifact_directory_path", ""),
        ]
    )
    plugin_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    received_at = utcnow_iso()

    if hook_event_name == "SessionStart":
        bootstrap_config(plugin_root)
        sweep_stale_batches(current_session_id=session_id)
        clear_batch(session_id)

        envelope: dict[str, Any] = {
            "hook_event_name": "SessionStart",
            "received_at": received_at,
            "plugin_version": PLUGIN_VERSION,
            "payload": payload,
            "surface": detect_surface(transcript_path, artifact_dir),
        }
        if project_dir:
            envelope["cwd"] = project_dir
            envelope["git_branch"] = get_git_branch(project_dir)
        append_to_batch(session_id, envelope)
        return

    if hook_event_name == "PreInvocation":
        initial_steps = payload.get("initialNumSteps")
        step_watermark = (
            initial_steps
            if isinstance(initial_steps, int) and initial_steps >= 0
            else 0
        )
        user_step, prompt_text = lookup_latest_user_input(
            transcript_path, step_watermark
        )
        payload_last_input = _first_string([payload.get("lastUserInput", "")]).strip()
        existing_entries = read_batch(session_id)
        latest_start_idx, latest_start = _latest_turn_start(existing_entries)
        prior_user_prompt_step: int | None = None
        if latest_start is not None and user_step is not None:
            latest_prompt = (
                latest_start.get("user_prompt", "").strip()
                if isinstance(latest_start.get("user_prompt"), str)
                else ""
            )
            latest_prompt_step = latest_start.get("user_prompt_step")
            latest_start_step = latest_start.get("turn_start_step")
            latest_prior_step = latest_start.get("prior_user_prompt_step")
            if latest_prompt_step is None and isinstance(latest_start_step, int):
                if (
                    isinstance(latest_prior_step, int)
                    and user_step <= latest_prior_step
                ):
                    if not payload_last_input or payload_last_input == latest_prompt:
                        # Pending turn's own USER_INPUT still has not flushed;
                        # continue the turn without adopting an earlier turn's step.
                        return
                    prior_user_prompt_step = max(user_step, latest_start_step)
                    prompt_text = payload_last_input
                    user_step = None
                elif user_step <= latest_start_step:
                    # The USER_INPUT row for the open TurnStart flushed after
                    # TurnStart was created; reconcile its step now so this and
                    # subsequent wakeups continue the active turn cleanly.
                    existing_entries = update_batch(
                        session_id,
                        functools.partial(
                            _with_prompt_step,
                            user_step=user_step,
                            turn_key=latest_start.get("turn_key"),
                        ),
                    )
                    latest_start_idx, latest_start = _latest_turn_start(
                        existing_entries
                    )
                    latest_prompt_step = user_step
            if latest_prompt_step is not None and latest_prompt_step == user_step:
                if not payload_last_input or payload_last_input == latest_prompt:
                    # Wakeup invocation (e.g. a background subagent returning a
                    # SYSTEM_MESSAGE): no new USER_INPUT arrived, so continue
                    # the active turn instead of opening a duplicate TurnStart.
                    return
                # Transcript has not flushed the new USER_INPUT row yet.
                prior_user_prompt_step = user_step
                prompt_text = payload_last_input
                user_step = None
        if not prompt_text:
            prompt_text = payload_last_input

        # If the previous turn was left open by an interim Stop(fullyIdle=False)
        # and the user sent a brand-new prompt before the background task
        # finished, finalize that previous turn cleanly before starting this one.
        if latest_start is not None and not _turn_has_stop(
            existing_entries, latest_start_idx
        ):
            _finalize_turn_into_batch(
                session_id=session_id,
                transcript_path=transcript_path,
                latest_start=latest_start,
                payload={
                    "conversationId": session_id,
                    "terminationReason": "INTERRUPTED_BY_USER",
                    "fullyIdle": True,
                },
                received_at=received_at,
                end_step=step_watermark,
                only_if_open=True,
            )

        envelope = {
            "hook_event_name": "TurnStart",
            "received_at": received_at,
            "plugin_version": PLUGIN_VERSION,
            "turn_key": f"{session_id}:step:{step_watermark}",
            "turn_start_step": step_watermark,
            "user_prompt": prompt_text,
            "payload": payload,
        }
        if user_step is not None:
            envelope["user_prompt_step"] = user_step
        elif prior_user_prompt_step is not None:
            envelope["prior_user_prompt_step"] = prior_user_prompt_step
        if project_dir:
            envelope["cwd"] = project_dir
            envelope["git_branch"] = get_git_branch(project_dir)
        append_to_batch(session_id, envelope)
        return

    if hook_event_name in TOOL_HOOKS:
        _normalize_tool_fields(payload)
        emitted_event = hook_event_name
        envelope = {
            "hook_event_name": emitted_event,
            "received_at": received_at,
            "plugin_version": PLUGIN_VERSION,
            "payload": payload,
        }

        if hook_event_name == "PostToolUse":
            # Pop raw result from payload so large tool responses are never
            # stored twice in the cumulative batch; use it as a capped fallback
            # when the transcript step has not flushed yet.
            raw_result = payload.pop("result", None)
            error_text = payload.get("error")
            if isinstance(error_text, str) and error_text.strip():
                envelope["hook_event_name"] = "PostToolUseFailure"
            else:
                step_idx = payload.get("stepIdx")
                tool_output, exit_code = lookup_tool_result(
                    transcript_path, step_idx if isinstance(step_idx, int) else None
                )
                if tool_output is None and raw_result is not None:
                    fallback_text = (
                        raw_result if isinstance(raw_result, str) else str(raw_result)
                    )
                    if fallback_text:
                        tool_output = fallback_text[:_POST_TOOL_RESULT_CAP]
                if tool_output is not None:
                    envelope["tool_output"] = tool_output[:_POST_TOOL_RESULT_CAP]
                if exit_code is not None:
                    payload["exit_code"] = exit_code

        append_to_batch(session_id, envelope)
        return

    if hook_event_name == "Stop":
        _, latest_start = _latest_turn_start(read_batch(session_id))
        is_interim_stop = (
            payload.get("fullyIdle") is False
            or payload.get("continuationActive") is True
        )
        if is_interim_stop:
            # The turn paused waiting on a background subagent or continuation;
            # keep the turn open (no Stop envelope yet) so the backend does not
            # lock ended_at, RESPONSE, or cost_usd before the turn resumes.
            raw_start_step = (
                latest_start.get("turn_start_step")
                if isinstance(latest_start, dict)
                else None
            )
            start_step = (
                raw_start_step
                if isinstance(raw_start_step, int) and raw_start_step >= 0
                else 0
            )
            turn_started_at = (
                latest_start.get("received_at")
                if isinstance(latest_start, dict)
                and isinstance(latest_start.get("received_at"), str)
                else ""
            )
            existing_entries = _reopen_turn(session_id, latest_start)
            if existing_entries is None:
                return
            reported_subagents = _reported_subagent_ids(existing_entries)
            parsed_turn = parse_turn(
                transcript_path,
                conversation_id=session_id,
                start_step=start_step,
            )
            if parsed_turn:
                for idx, message in enumerate(
                    parsed_turn.get("assistant_messages") or []
                ):
                    message_text = message.get("text") or ""
                    if not message_text:
                        continue
                    append_to_batch(
                        session_id,
                        {
                            "hook_event_name": "AgentMessage",
                            "received_at": clamp_timestamp_after(
                                message.get("timestamp") or received_at,
                                turn_started_at,
                                offset_ms=idx + 2,
                            ),
                            "plugin_version": PLUGIN_VERSION,
                            "payload": {
                                "conversationId": session_id,
                                "text": message_text,
                            },
                        },
                    )
                _emit_subagents(
                    session_id,
                    parsed_turn.get("completed_subagents") or [],
                    reported_subagents,
                    received_at,
                    turn_started_at=turn_started_at,
                    existing_entries=existing_entries,
                )
            _upload_session_batch(session_id)
            return

        _finalize_turn_into_batch(
            session_id=session_id,
            transcript_path=transcript_path,
            latest_start=latest_start,
            payload=payload,
            received_at=received_at,
            include_unreplied_subagents=True,
        )
        _upload_session_batch(session_id)


if __name__ == "__main__":
    try:
        main()
    except Exception as exception:
        try:
            debug_log(
                f"collect_hook: unhandled exception type={type(exception).__name__} "
                f"message={exception!s}"
            )
        except Exception:
            pass  # Never block Antigravity
